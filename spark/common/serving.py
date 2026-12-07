"""Writes to the Postgres serving database (live state and alerts for the API).

Why psycopg from the driver instead of Spark's JDBC sink: each micro-batch carries at most a
few thousand rows, and we need `INSERT ... ON CONFLICT DO UPDATE` (upserts), which the JDBC
sink cannot express. Every statement is idempotent, so replaying a micro-batch after a crash
leaves the same end state.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Any

import pandas as pd
import psycopg
from psycopg.types.json import Jsonb

LIVE_VEHICLE_COLUMNS = (
    "vehicle_id", "trip_id", "route_id", "route_short_name", "direction_id", "lat", "lon",
    "bearing", "speed_kmph", "current_stop_sequence", "current_status", "occupancy_status",
    "schedule_deviation_s", "dist_along_shape_m", "h3_cell", "event_ts",
)  # fmt: skip

STALE_VEHICLE_S = 180  # a bus not heard from for 3 simulated minutes leaves the live map
ALERT_RETENTION_H = 24


def dsn_from_env() -> str:
    """Build a libpq connection string from the same env vars Compose uses."""
    return (
        f"host={os.getenv('POSTGRES_HOST', 'localhost')} "
        f"port={os.getenv('POSTGRES_PORT', '5432')} "
        f"dbname={os.getenv('POSTGRES_DB', 'transit')} "
        f"user={os.getenv('POSTGRES_USER', 'transit')} "
        f"password={os.getenv('POSTGRES_PASSWORD', '')}"
    )


def _none(v: Any) -> Any:
    """pandas NA/NaN -> None for the database driver."""
    return None if v is None or (not isinstance(v, (list, dict, str)) and pd.isna(v)) else v


def upsert_live_vehicles(conn: psycopg.Connection[Any], latest: pd.DataFrame) -> int:
    """Upsert one row per vehicle; ignores rows older than what is already stored."""
    if latest.empty:
        return 0
    cols = ", ".join(LIVE_VEHICLE_COLUMNS)
    placeholders = ", ".join(["%s"] * len(LIVE_VEHICLE_COLUMNS))
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in LIVE_VEHICLE_COLUMNS[1:])
    # Column names come from the constant above, never from input, so the f-string is safe.
    sql = (
        f"INSERT INTO serving.live_vehicles ({cols}, updated_at) VALUES ({placeholders}, now()) "  # noqa: S608
        f"ON CONFLICT (vehicle_id) DO UPDATE SET {updates}, updated_at = now() "
        "WHERE serving.live_vehicles.event_ts <= EXCLUDED.event_ts"
    )
    frame = latest.assign(
        event_ts=pd.to_datetime(latest["timestamp"], unit="s", utc=True).dt.to_pydatetime()
    )
    rows = [
        tuple(_none(getattr(r, c)) for c in LIVE_VEHICLE_COLUMNS)
        for r in frame.itertuples(index=False)
    ]
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
        # Retire buses that finished their trip (no update for a while, in event time).
        cur.execute(
            "DELETE FROM serving.live_vehicles WHERE event_ts < "
            "(SELECT max(event_ts) FROM serving.live_vehicles) - make_interval(secs => %s)",
            (STALE_VEHICLE_S,),
        )
    return len(rows)


def upsert_alerts(conn: psycopg.Connection[Any], alerts: Sequence[dict[str, Any]]) -> int:
    """Insert alerts; a repeated id updates severity/details (a stall that keeps growing)."""
    if not alerts:
        return 0
    sql = (
        "INSERT INTO serving.live_alerts "
        "(alert_id, alert_type, severity, route_id, vehicle_ids, lat, lon, details, event_ts) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (alert_id) DO UPDATE SET severity = EXCLUDED.severity, "
        "details = EXCLUDED.details, "
        "event_ts = GREATEST(serving.live_alerts.event_ts, EXCLUDED.event_ts)"
    )
    rows = [
        (
            a["alert_id"],
            a["alert_type"],
            a["severity"],
            a["route_id"],
            a["vehicle_ids"],
            a["lat"],
            a["lon"],
            Jsonb(a["details"]),
            a["event_ts"],
        )
        for a in alerts
    ]
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
        cur.execute(
            "DELETE FROM serving.live_alerts WHERE event_ts < now() - make_interval(hours => %s) "
            "AND event_ts < (SELECT max(event_ts) FROM serving.live_alerts) "
            "- make_interval(hours => %s)",
            (ALERT_RETENTION_H, ALERT_RETENTION_H),
        )
    return len(rows)


def record_batch(
    conn: psycopg.Connection[Any], job: str, rows: int, details: dict[str, Any]
) -> None:
    """Log a micro-batch for the Pipeline page."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO serving.pipeline_runs "
            "(job_name, status, finished_at, rows_written, details) "
            "VALUES (%s, 'success', now(), %s, %s)",
            (job, rows, Jsonb(details)),
        )
