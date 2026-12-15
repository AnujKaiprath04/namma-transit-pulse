"""API test fixtures: a throwaway Postgres database with the real schema and a tiny network.

Why a real Postgres instead of mocks: the endpoints are SQL (trigram search, haversine,
DISTINCT ON, JSONB), and mocking the database would test nothing that matters. The fixture
creates `<POSTGRES_DB>_apitest`, applies every file in infra/postgres/init/, loads a few
rows, and drops the database afterwards. Without a reachable Postgres the tests are skipped
locally; CI sets API_TESTS_REQUIRE_DB=1 so they fail instead.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app.corridors import corridor_cells
from app.main import create_app

from apitest_support import SIM_NOW, FakeControl, make_settings

INIT_DIR = Path(__file__).resolve().parents[2] / "infra" / "postgres" / "init"


def _dsn(dbname: str) -> str:
    return (
        f"host={os.getenv('POSTGRES_HOST', 'localhost')} "
        f"port={os.getenv('POSTGRES_PORT', '5432')} "
        f"user={os.getenv('POSTGRES_USER', 'transit')} "
        f"password={os.getenv('POSTGRES_PASSWORD', '')} dbname={dbname}"
    )


@pytest.fixture(scope="session")
def test_db() -> Iterator[str]:
    name = f"{os.getenv('POSTGRES_DB', 'transit')}_apitest"
    try:
        admin = psycopg.connect(_dsn("postgres"), autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as exc:
        if os.getenv("API_TESTS_REQUIRE_DB") == "1":
            raise
        pytest.skip(f"Postgres not reachable for API tests: {exc}")
    with admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.execute(f'CREATE DATABASE "{name}"')
    dsn = _dsn(name)
    with psycopg.connect(dsn, autocommit=True) as conn:
        for f in sorted(INIT_DIR.glob("*.sql")):
            conn.execute(f.read_text().encode())  # trusted repo files
        _load(conn)
    yield dsn
    with psycopg.connect(_dsn("postgres"), autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _load(conn: psycopg.Connection[Any]) -> None:
    def ins(table: str, rows: list[tuple[Any, ...]]) -> None:
        ph = ", ".join(["%s"] * len(rows[0]))
        with conn.cursor() as cur:
            cur.executemany(f"INSERT INTO serving.{table} VALUES ({ph})", rows)

    ins(
        "routes",
        [
            ("R500D", "500-D", "Central Silk Board ⇔ Hebbala", "Ordinary", True, 3, 38.1, 324,
             300.0, "05:00", "23:10", 18.2, 120.5),
            ("RV500D", "V-500D", "Central Silk Board ⇔ Hebbala", "Vajra", True, 2, 38.3, 285,
             260.0, "06:00", "22:00", 19.0, 118.0),
            ("R335E", "335-E", "Kempegowda Bus Station ⇔ Kadugodi", "Ordinary", False, 2, 25.0,
             120, 110.0, "05:30", "22:30", 16.0, 95.0),
        ],
    )  # fmt: skip
    ins(
        "route_variants",
        [("R500D", 0, "S1", "Hebbala", 300), ("R500D", 1, "S2", "Central Silk Board", 290)],
    )
    ins(
        "shapes",
        [
            ("S1", 3000.0, Jsonb([[77.62, 12.917], [77.61, 12.93], [77.60, 12.95]])),
            ("S2", 3000.0, Jsonb([[77.60, 12.95], [77.62, 12.917]])),
        ],
    )
    ins(
        "stops",
        [
            ("ST1", "1001", "Central Silk Board", "ಸೆಂಟ್ರಲ್ ಸಿಲ್ಕ್ ಬೋರ್ಡ್", 12.917, 77.622, 900, 80),
            ("ST2", "1002", "Madiwala", "ಮಡಿವಾಳ", 12.929, 77.619, 400, 30),
            ("ST3", "1003", "Hebbala", "ಹೆಬ್ಬಾಳ", 13.0358, 77.597, 700, 60),
            ("KBS", "2001", "Kempegowda Bus Station", "ಕೆಂಪೇಗೌಡ ಬಸ್ ನಿಲ್ದಾಣ", 12.9775, 77.5714,
             9000, 320),
        ],
    )  # fmt: skip
    square = Jsonb(
        {
            "type": "MultiPolygon",
            "coordinates": [
                [[[77.60, 12.90], [77.63, 12.90], [77.63, 12.93], [77.60, 12.93], [77.60, 12.90]]]
            ],
        }
    )
    ins(
        "ward_coverage",
        [
            (151, "Koramangala", "BTM Layout", 40000, 5.0, 8000.0, 20, 6000, 80, 5.0, 150.0,
             4.0, 92.5, 2, 12.915, 77.615, square),
            (7, "Byatarayanapura", "Byatarayanapura", 30000, 10.0, 3000.0, 3, 300, 12, 1.0, 10.0,
             0.3, 40.0, 1, 13.06, 77.59, square),
        ],
    )  # fmt: skip
    ins(
        "metro_lines",
        [
            ("PURPLE", "Purple", "Whitefield - Challaghatta", "#8C2877", 346, 37, 43.4,
             Jsonb([[77.70, 12.99], [77.57, 12.97]])),
            ("GREEN", "Green", "Madavara - Silk Institute", "#009933", 310, 32, 33.1,
             Jsonb([[77.57, 13.05], [77.57, 12.86]])),
        ],
    )  # fmt: skip
    ins(
        "metro_stations",
        [
            ("MJST", "Majestic", "ಮೆಜೆಸ್ಟಿಕ್", 12.976, 77.572, ["GREEN", "PURPLE"], True, 651, 54.0,
             "05:00", "23:59", 155.3, "Kempegowda Bus Station", 9, 845, 0, None, 19395, 1375.5, 3),
            ("DKIA", "Hoodi", None, 12.989, 77.711, ["PURPLE"], False, 265, 14.5, "05:15", "00:06",
             7.0, "Hoodi Metro Station", 2, 87, 2, "MF-1C, MF-9", 533, 40.0, 1),
            ("SSHP", "Sri Sathya Sai Hospital", None, 12.98, 77.73, ["PURPLE"], False, 260, 14.0,
             "05:15", "23:50", 130.0, "Sathya Sai Hospital", 2, 32, 4, "MF-1G, MF-3", 1798, 132.0,
             2),
        ],
    )  # fmt: skip
    ins(
        "route_stops",
        [
            ("R500D", 0, 1, "ST1", 0.0, 0),
            ("R500D", 0, 2, "ST2", 1500.0, 300),
            ("R500D", 0, 3, "ST3", 3000.0, 600),
            ("R500D", 1, 1, "ST3", 0.0, 0),
            ("R500D", 1, 2, "ST1", 3000.0, 540),
        ],
    )
    hosur = corridor_cells("hosur-road")
    ins(
        "corridor_speed_hourly",
        [
            (hosur[0], 9, 1, 10.0, 9.0, 100, 5),
            (hosur[1], 9, 1, 20.0, 19.0, 300, 7),
            (hosur[1], 18, 5, 8.0, 7.5, 50, 4),
            ("8861892e1bfffff", 9, 1, 30.0, 30.0, 10, 1),  # off-corridor
        ],
    )
    ins(
        "headway_regularity",
        [("R500D", 0, 8, 5, 600.0, 0.4, 0.2), ("R500D", 0, 9, 6, 480.0, 0.9, 0.5)],
    )
    ins("route_stop_delay", [("R500D", 0, 1, 30.0, 90.0, 40), ("R500D", 0, 2, 120.0, 400.0, 35)])

    now = datetime.now(UTC)
    live_cols = (
        "vehicle_id, trip_id, route_id, route_short_name, direction_id, lat, lon, bearing, "
        "speed_kmph, current_stop_sequence, current_status, occupancy_status, "
        "schedule_deviation_s, dist_along_shape_m, h3_cell, event_ts, updated_at"
    )
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO serving.live_vehicles ({live_cols}) VALUES "
            "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [
                ("KA01", "T1", "R500D", "500-D", 0, 12.92, 77.62, 10.0, 18.0, 2,
                 "IN_TRANSIT_TO", "MANY_SEATS_AVAILABLE", 0, 500.0, None, SIM_NOW, now),
                ("KA02", "T2", "R500D", "500-D", 0, 12.95, 77.60, 15.0, 22.0, 3,
                 "IN_TRANSIT_TO", "FEW_SEATS_AVAILABLE", 600, 2500.0, None, SIM_NOW, now),
                ("KA03", "T3", "R335E", "335-E", 0, 12.98, 77.70, 90.0, 0.0, 5,
                 "STOPPED_AT", "STANDING_ROOM_ONLY", -30, 900.0, None,
                 SIM_NOW - timedelta(seconds=20), now),
                # Stale: the stream stopped updating it 20 minutes ago.
                ("KA99", "T9", "R335E", "335-E", 1, 12.97, 77.65, 0.0, 0.0, 1,
                 "STOPPED_AT", None, 100, 0.0, None, SIM_NOW - timedelta(hours=1),
                 now - timedelta(minutes=20)),
            ],
        )  # fmt: skip
        cur.executemany(
            "INSERT INTO serving.live_alerts (alert_id, alert_type, severity, route_id, "
            "vehicle_ids, lat, lon, details, event_ts) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            [
                ("A1", "bunching", "warning", "R500D", ["KA01", "KA02"], 12.93, 77.61,
                 Jsonb({"gap_m": 180.0}), SIM_NOW - timedelta(minutes=5)),
                ("A2", "stall", "critical", "R335E", ["KA03"], 12.98, 77.70,
                 Jsonb({"stalled_s": 600}), SIM_NOW),
                ("A3", "congestion", "warning", None, None, 12.91, 77.63,
                 Jsonb({"avg_speed_kmph": 6.1}), SIM_NOW - timedelta(hours=2)),
            ],
        )  # fmt: skip
        cur.executemany(
            "INSERT INTO serving.pipeline_runs (job_name, status, started_at, finished_at, "
            "rows_written, details) VALUES (%s, 'success', %s, %s, %s, %s)",
            [
                ("export_serving", now - timedelta(hours=1), now - timedelta(hours=1), 100,
                 Jsonb({"routes": 3})),
                ("stream_positions.live", now - timedelta(seconds=30),
                 now - timedelta(seconds=20), 290,
                 Jsonb({"batch_id": 7, "input_rows": 300, "duration_s": 6.5, "rows_per_s": 46.2,
                        "rejected_rows": 10, "active_vehicles": 3})),
                ("stream_positions.live", now - timedelta(seconds=15),
                 now - timedelta(seconds=5), 295,
                 Jsonb({"batch_id": 8, "input_rows": 300, "duration_s": 7.0, "rows_per_s": 42.9,
                        "rejected_rows": 5, "active_vehicles": 3})),
            ],
        )  # fmt: skip
        cur.executemany(
            "INSERT INTO serving.pipeline_runs (job_name, status, started_at, finished_at, "
            "rows_written, details) VALUES (%s, %s, %s, %s, %s, %s)",
            [
                ("airflow.weather", "failed", now - timedelta(hours=2), now - timedelta(hours=2),
                 None, Jsonb({"failed_tasks": ["ingest"]})),
                ("airflow.weather", "success", now - timedelta(hours=1), now - timedelta(hours=1),
                 None, Jsonb({"failed_tasks": []})),
                ("quality.silver.stops", "failed", now - timedelta(hours=3),
                 now - timedelta(hours=3), 10171,
                 Jsonb({"evaluated": 9, "passed": 8, "failed_critical": 1})),
            ],
        )  # fmt: skip


@pytest.fixture()
def control() -> FakeControl:
    return FakeControl()


@pytest.fixture()
def client(test_db: str, control: FakeControl) -> Iterator[TestClient]:
    app = create_app(make_settings(test_db), control=control)
    with TestClient(app) as c:
        yield c
