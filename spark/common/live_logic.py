"""Per-micro-batch logic for live GPS: map-matching, schedule deviation and alert rules.

Why plain pandas/numpy (not Spark expressions): one micro-batch is a few thousand rows, and
these rules need per-route geometry and per-vehicle memory (how long has this bus been
stopped?). Running them on the driver inside `foreachBatch` keeps each rule a small, pure,
unit-testable function, while Spark still owns the parts it is best at: reading Kafka with
checkpoints, exactly-once Delta writes and windowed aggregation (see stream_positions.py).

Alert rules (PROJECT_CONTEXT section 9):
* Bunching   - two buses on the same route and direction within 300 m along the shape.
* Stall      - speed < 2 km/h for more than 5 minutes, away from any stop.
* Congestion - H3 cell (res 8) average speed < 8 km/h over 5 minutes with >= 3 buses
               (aggregated by Spark; `congestion_alerts` only applies the thresholds).
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import numpy as np
import numpy.typing as npt
import pandas as pd

FloatArray = npt.NDArray[np.float64]
IST = timezone(timedelta(hours=5, minutes=30))

# Service-area box: the spec's city box (12.7-13.3, 77.3-77.9) leaves out 575 real BMTC stops
# on suburban routes (Hosur, Anekal, Nelamangala...), so GPS is validated against the area
# the network actually covers.
VALID_LAT = (12.5, 13.5)
VALID_LON = (77.0, 78.1)
MAX_SPEED_KMPH = 80.0
MAX_OFF_ROUTE_M = 150.0  # GPS further than this from the trip's shape is "off route"

BUNCHING_GAP_M = 300.0
BUNCHING_TERMINAL_M = 300.0  # buses queueing at a terminal are not bunching
BUNCHING_COOLDOWN_S = 600
STALL_SPEED_KMPH = 2.0
STALL_MIN_S = 300
STOP_PROXIMITY_M = 50.0
CONGESTION_SPEED_KMPH = 8.0
CONGESTION_MIN_VEHICLES = 3
H3_RESOLUTION = 8


# ---------------------------------------------------------------------- geometry
@dataclass(frozen=True)
class ShapeIndex:
    """Shape polyline for projecting GPS points onto it."""

    dist_m: FloatArray
    lat: FloatArray
    lon: FloatArray

    def project(self, lat: float, lon: float, hint_m: float | None = None) -> tuple[float, float]:
        """Return (distance along shape, perpendicular offset), both in metres.

        Works in a local flat projection around the point (fine at bus scale). When a route
        doubles back on itself, `hint_m` (the bus's previous distance) breaks ties in favour
        of the segment closest to where the bus was.
        """
        kx = 111_320.0 * math.cos(math.radians(lat))
        ky = 110_540.0
        x = (self.lon - lon) * kx
        y = (self.lat - lat) * ky
        if len(x) == 1:
            return float(self.dist_m[0]), float(math.hypot(x[0], y[0]))
        ax, ay, bx, by = x[:-1], y[:-1], x[1:], y[1:]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = np.clip(np.where(seg2 > 0, -(ax * dx + ay * dy) / np.where(seg2 > 0, seg2, 1), 0), 0, 1)
        px, py = ax + t * dx, ay + t * dy
        offset = np.hypot(px, py)
        along = self.dist_m[:-1] + t * (self.dist_m[1:] - self.dist_m[:-1])
        score = offset.copy()
        if hint_m is not None:
            # Penalise jumps far from the previous position (and going backwards).
            score = score + 0.05 * np.abs(along - hint_m) + np.where(along < hint_m - 50, 200, 0)
        i = int(np.argmin(score))
        return float(along[i]), float(offset[i])


@dataclass(frozen=True)
class TripSchedule:
    """When a trip is due where: stop distances and scheduled times (service-day seconds)."""

    shape_id: str
    stop_dist_m: FloatArray
    arrival_s: FloatArray

    def scheduled_time_at(self, dist_m: float) -> float:
        return float(np.interp(dist_m, self.stop_dist_m, self.arrival_s))

    def deviation_s(self, dist_m: float, local_tod_s: float) -> int:
        """Positive = late. Picks today's or yesterday's service clock (trips past 24:00)."""
        due = self.scheduled_time_at(dist_m)
        today, yesterday = local_tod_s - due, local_tod_s + 86_400 - due
        return round(today if abs(today) <= abs(yesterday) else yesterday)

    def distance_to_nearest_stop(self, dist_m: float) -> float:
        return float(np.min(np.abs(self.stop_dist_m - dist_m)))

    @property
    def length_m(self) -> float:
        return float(self.stop_dist_m[-1])


@dataclass
class ReferenceData:
    """Static network data the live rules need, keyed for O(1) lookup."""

    shapes: dict[str, ShapeIndex]
    trips: dict[str, TripSchedule]


# ---------------------------------------------------------------------- validation + enrichment
def local_time_of_day(epoch_s: float) -> float:
    dt = datetime.fromtimestamp(epoch_s, IST)
    return dt.hour * 3600 + dt.minute * 60 + dt.second


def validate(
    df: pd.DataFrame, now_epoch_s: float | None = None, max_future_s: float | None = None
) -> pd.Series:
    """Return a reject reason per row ('' when valid).

    `max_future_s` rejects timestamps too far ahead of the wall clock. It is off by default
    because a simulator running at 10x speed legitimately produces "future" event times;
    a real GTFS-RT feed would set it (e.g. 300 s) via STREAM_MAX_FUTURE_S.
    """
    now = now_epoch_s if now_epoch_s is not None else datetime.now(UTC).timestamp()
    future_limit = now + max_future_s if max_future_s is not None else float("inf")
    reason = pd.Series("", index=df.index, dtype=object)
    checks = [
        (df["vehicle_id"].isna() | (df["vehicle_id"] == ""), "missing_vehicle_id"),
        (df["lat"].isna() | df["lon"].isna(), "missing_position"),
        (~df["lat"].between(*VALID_LAT) | ~df["lon"].between(*VALID_LON), "outside_service_area"),
        (df["speed_kmph"].notna() & ~df["speed_kmph"].between(0, MAX_SPEED_KMPH), "bad_speed"),
        (df["timestamp"] > future_limit, "timestamp_in_future"),
    ]
    for mask, why in checks:
        reason = reason.mask(mask.fillna(True) & (reason == ""), why)
    return reason


def enrich(
    df: pd.DataFrame, ref: ReferenceData, last_dist: dict[str, float] | None = None
) -> pd.DataFrame:
    """Add map-matching and schedule columns to valid positions.

    New columns: matched_trip, dist_along_shape_m, offset_m, off_route,
    schedule_deviation_s, near_stop, h3_cell.
    """
    import h3

    last_dist = last_dist if last_dist is not None else {}
    out = df.copy()
    n = len(out)
    matched = np.zeros(n, dtype=bool)
    dist = np.full(n, np.nan)
    offset = np.full(n, np.nan)
    deviation = np.full(n, np.nan)
    near_stop = np.zeros(n, dtype=bool)

    for i, row in enumerate(out.itertuples(index=False)):
        sched = ref.trips.get(str(row.trip_id))
        shape = ref.shapes.get(sched.shape_id) if sched else None
        if sched is None or shape is None:
            continue
        matched[i] = True
        d, off = shape.project(float(row.lat), float(row.lon), last_dist.get(str(row.vehicle_id)))
        dist[i], offset[i] = d, off
        deviation[i] = sched.deviation_s(d, local_time_of_day(float(row.timestamp)))
        near_stop[i] = sched.distance_to_nearest_stop(d) <= STOP_PROXIMITY_M

    out["matched_trip"] = matched
    out["dist_along_shape_m"] = np.round(dist, 1)
    out["offset_m"] = np.round(offset, 1)
    out["off_route"] = offset > MAX_OFF_ROUTE_M
    out["schedule_deviation_s"] = pd.array(
        [None if np.isnan(v) else int(v) for v in deviation], dtype="Int64"
    )
    out["near_stop"] = near_stop
    out["h3_cell"] = [
        h3.latlng_to_cell(float(lat), float(lon), H3_RESOLUTION)
        for lat, lon in zip(out["lat"], out["lon"], strict=True)
    ]
    return out


def latest_per_vehicle(df: pd.DataFrame) -> pd.DataFrame:
    """Keep each vehicle's most recent position in the batch."""
    return df.sort_values("timestamp").drop_duplicates("vehicle_id", keep="last")


# ---------------------------------------------------------------------- alerts
def alert_id(*parts: object) -> str:
    """Deterministic id, so re-processing a micro-batch never duplicates an alert."""
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:20]


def _alert(
    kind: str,
    severity: str,
    key: Iterable[object],
    route_id: str | None,
    vehicle_ids: list[str],
    lat: float,
    lon: float,
    event_epoch_s: float,
    details: dict[str, Any],
) -> dict[str, Any]:
    return {
        "alert_id": alert_id(kind, *key),
        "alert_type": kind,
        "severity": severity,
        "route_id": route_id,
        "vehicle_ids": vehicle_ids,
        "lat": round(lat, 6),
        "lon": round(lon, 6),
        "details": details,
        "event_ts": datetime.fromtimestamp(event_epoch_s, UTC),
    }


def detect_bunching(
    latest: pd.DataFrame, ref: ReferenceData, cooldown_s: int = BUNCHING_COOLDOWN_S
) -> list[dict[str, Any]]:
    """Consecutive buses on the same route+direction closer than 300 m along the shape.

    The alert id includes a cooldown bucket, so a pair that stays bunched raises one alert
    per 10 minutes instead of one per micro-batch.
    """
    alerts: list[dict[str, Any]] = []
    ok = latest[latest["matched_trip"] & ~latest["off_route"].fillna(True)]
    for (route_id, direction_id), g in ok.groupby(["route_id", "direction_id"]):
        g = g.sort_values("dist_along_shape_m")
        rows = list(g.itertuples(index=False))
        for a, b in itertools.pairwise(rows):
            gap = float(b.dist_along_shape_m - a.dist_along_shape_m)
            length = ref.trips[str(a.trip_id)].length_m
            at_terminal = min(a.dist_along_shape_m, b.dist_along_shape_m) < BUNCHING_TERMINAL_M or (
                max(a.dist_along_shape_m, b.dist_along_shape_m) > length - BUNCHING_TERMINAL_M
            )
            if gap >= BUNCHING_GAP_M or at_terminal:
                continue
            ts = max(int(a.timestamp), int(b.timestamp))
            pair = sorted([str(a.vehicle_id), str(b.vehicle_id)])
            alerts.append(
                _alert(
                    "bunching",
                    "critical" if gap < 100 else "warning",
                    (route_id, direction_id, *pair, ts // cooldown_s),
                    str(route_id),
                    pair,
                    (float(a.lat) + float(b.lat)) / 2,
                    (float(a.lon) + float(b.lon)) / 2,
                    ts,
                    {
                        "gap_m": round(gap, 1),
                        "route_short_name": str(a.route_short_name),
                        "direction_id": int(direction_id),
                        "dist_along_shape_m": round(float(a.dist_along_shape_m), 1),
                    },
                )
            )
    return alerts


@dataclass
class StallTracker:
    """Remembers since when each bus has been stationary away from a stop."""

    stopped_since: dict[str, int] = field(default_factory=dict)

    def update(self, latest: pd.DataFrame) -> list[dict[str, Any]]:
        alerts: list[dict[str, Any]] = []
        for row in latest.itertuples(index=False):
            vid = str(row.vehicle_id)
            ts = int(row.timestamp)
            stationary = (row.speed_kmph is not None) and float(row.speed_kmph) < STALL_SPEED_KMPH
            if not stationary or bool(row.near_stop):
                self.stopped_since.pop(vid, None)
                continue
            since = self.stopped_since.setdefault(vid, ts)
            duration = ts - since
            if duration > STALL_MIN_S:
                alerts.append(
                    _alert(
                        "stall",
                        "critical" if duration > 900 else "warning",
                        (vid, since),  # one alert per stall episode (upserted as it grows)
                        str(row.route_id),
                        [vid],
                        float(row.lat),
                        float(row.lon),
                        ts,
                        {
                            "stalled_for_s": duration,
                            "route_short_name": str(row.route_short_name),
                            "stopped_since": datetime.fromtimestamp(since, UTC).isoformat(),
                        },
                    )
                )
        return alerts

    def forget(self, active_vehicle_ids: set[str]) -> None:
        for vid in set(self.stopped_since) - active_vehicle_ids:
            del self.stopped_since[vid]


def _as_ist(value: Any) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    return ts.tz_localize("Asia/Kolkata") if ts.tzinfo is None else ts


def congestion_alerts(windows: pd.DataFrame) -> list[dict[str, Any]]:
    """Apply the congestion thresholds to 5-minute H3 aggregates.

    Expects columns: h3_cell, window_start (datetime), window_end, avg_speed_kmph,
    vehicles, lat, lon. Naive datetimes are IST wall time: Spark hands timestamps to pandas
    in the session time zone (Asia/Kolkata) without a zone attached.
    """
    import h3

    alerts: list[dict[str, Any]] = []
    hit = windows[
        (windows["avg_speed_kmph"] < CONGESTION_SPEED_KMPH)
        & (windows["vehicles"] >= CONGESTION_MIN_VEHICLES)
    ]
    for row in hit.itertuples(index=False):
        lat, lon = h3.cell_to_latlng(str(row.h3_cell))
        start_ts, end_ts = _as_ist(row.window_start), _as_ist(row.window_end)
        end = end_ts.timestamp()
        alerts.append(
            _alert(
                "congestion",
                "critical" if row.avg_speed_kmph < 4 else "warning",
                (row.h3_cell, start_ts.isoformat()),
                None,
                [],
                lat,
                lon,
                end,
                {
                    "h3_cell": str(row.h3_cell),
                    "avg_speed_kmph": round(float(row.avg_speed_kmph), 1),
                    "vehicles": int(row.vehicles),
                    "window_start": start_ts.isoformat(),
                },
            )
        )
    return alerts


def alert_to_json(alert: dict[str, Any]) -> str:
    """Serialise an alert for the `bmtc.alerts` Kafka topic."""
    out = dict(alert)
    out["event_ts"] = alert["event_ts"].isoformat()
    return json.dumps(out, separators=(",", ":"))
