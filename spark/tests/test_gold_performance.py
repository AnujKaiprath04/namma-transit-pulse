"""Gold performance marts and the serving export's pure helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
from pyspark.sql import DataFrame, SparkSession

from jobs.export_serving import shape_rows, simplify
from jobs.gold_performance import (
    build_corridor_speed_hourly,
    build_headway_regularity,
    build_midpoint_passes,
    build_route_stop_delay,
)

IST = timezone(timedelta(hours=5, minutes=30))
# Monday 8 Dec 2025, 08:00 IST
T0 = datetime(2025, 12, 8, 8, 0, tzinfo=IST)

GPS_COLS = [
    "vehicle_id",
    "trip_id",
    "route_id",
    "direction_id",
    "event_ts",
    "speed_kmph",
    "h3_cell",
    "near_stop",
    "matched_trip",
    "off_route",
    "dist_along_shape_m",
    "current_stop_sequence",
    "schedule_deviation_s",
]


def _gps(spark: SparkSession, rows: list[tuple[object, ...]]) -> DataFrame:
    pdf = pd.DataFrame(rows, columns=GPS_COLS)
    pdf["event_ts"] = pd.to_datetime(pdf["event_ts"], utc=True)
    return spark.createDataFrame(pdf)


def _row(
    vehicle: str,
    trip: str,
    minutes: float,
    dist: float,
    *,
    speed: float = 20.0,
    cell: str = "c1",
    near_stop: bool = False,
    seq: int = 1,
    delay: float = 60.0,
) -> tuple[object, ...]:
    ts = T0 + timedelta(minutes=minutes)
    return (vehicle, trip, "R1", 0, ts, speed, cell, near_stop, True, False, dist, seq, delay)


def test_corridor_speed_uses_ist_hour_and_skips_stops(spark: SparkSession) -> None:
    gps = _gps(
        spark,
        [
            _row("v1", "t1", 0, 100, speed=10),
            _row("v2", "t2", 5, 100, speed=30),
            _row("v3", "t3", 10, 100, speed=0, near_stop=True),  # dwell, excluded
        ],
    )
    rows = build_corridor_speed_hourly(gps).collect()
    assert len(rows) == 1
    r = rows[0]
    assert (r["h3_cell"], r["hour"], r["weekday"]) == ("c1", 8, 1)  # 08:00 IST, Monday
    assert r["avg_speed_kmph"] == 20.0
    assert (r["observations"], r["vehicles"]) == (2, 2)


def test_midpoint_passes_ignore_buses_first_seen_past_midpoint(spark: SparkSession) -> None:
    trips = spark.createDataFrame(
        [("t1", "s1"), ("t2", "s1"), ("t3", "s1")], ["trip_id", "shape_id"]
    )
    shape_lines = spark.createDataFrame([("s1", 1000.0)], ["shape_id", "shape_dist_max_m"])
    gps = _gps(
        spark,
        [
            # t1 crosses 500 m between minute 1 and 2: a real pass at minute 2.
            _row("v1", "t1", 1, 400),
            _row("v1", "t1", 2, 520),
            _row("v1", "t1", 3, 640),
            # t2 is first seen at 700 m (feed started mid-trip): no pass.
            _row("v2", "t2", 1, 700),
            _row("v2", "t2", 2, 800),
            # t3 never reaches the midpoint: no pass.
            _row("v3", "t3", 1, 100),
        ],
    )
    passes = build_midpoint_passes(gps, shape_lines, trips).collect()
    assert [(p["trip_id"], p["pass_ts"]) for p in passes] == [
        ("t1", (T0 + timedelta(minutes=2)).astimezone().replace(tzinfo=None))  # local, as collected
    ]


def test_headway_regularity_flags_bunching(spark: SparkSession) -> None:
    # Passes at 08:00, 08:10, 08:11, 08:30 -> headways 600, 60, 1140 s.
    passes = spark.createDataFrame(
        [
            ("R1", 0, f"t{i}", T0.date(), T0 + timedelta(minutes=m))
            for i, m in enumerate([0, 10, 11, 30])
        ],
        ["route_id", "direction_id", "trip_id", "service_date", "pass_ts"],
    )
    rows = build_headway_regularity(passes).orderBy("hour").collect()
    assert len(rows) == 1
    r = rows[0]
    assert r["hour"] == 8
    assert r["headways"] == 3
    assert r["mean_headway_s"] == 600.0
    expected_cov = float(np.std([600, 60, 1140]) / 600)
    assert abs(r["headway_cov"] - round(expected_cov, 3)) < 1e-9
    # 60 s < 0.25 x 600 s: one of three headways is bunched.
    assert r["bunching_rate"] == round(1 / 3, 3)


def test_route_stop_delay(spark: SparkSession) -> None:
    gps = _gps(
        spark,
        [_row("v1", "t1", 0, 0, seq=3, delay=d) for d in (0, 100, 200, 300, 400)],
    )
    r = build_route_stop_delay(gps).collect()[0]
    assert (r["stop_sequence"], r["avg_delay_s"], r["observations"]) == (3, 200.0, 5)
    assert r["p90_delay_s"] in (300.0, 400.0)  # percentile_approx picks an observed value


def test_simplify_drops_collinear_points_keeps_corners() -> None:
    # An L: straight east for 10 points, then straight north for 10 points.
    lon = np.r_[np.linspace(77.0, 77.01, 10), np.full(10, 77.01)]
    lat = np.r_[np.full(10, 12.9), np.linspace(12.9, 12.91, 10)]
    keep = simplify(lon, lat, 5.0)
    assert keep == [0, 9, 19]


def test_simplify_keeps_short_lines() -> None:
    assert simplify(np.array([77.0, 77.1]), np.array([12.9, 12.9]), 5.0) == [0, 1]


def test_shape_rows_groups_by_shape_and_reports_length() -> None:
    shapes = pd.DataFrame(
        {
            "shape_id": ["b", "a", "a", "a", "b"],
            "shape_pt_sequence": [2, 3, 1, 2, 1],
            "lon": [77.02, 77.002, 77.0, 77.001, 77.01],
            "lat": [12.9, 12.9, 12.9, 12.9, 12.9],
            "shape_dist_m": [1090.0, 217.0, 0.0, 108.0, 0.0],
        }
    )
    out = {sid: (length, coords) for sid, length, coords in shape_rows(shapes)}
    assert set(out) == {"a", "b"}
    assert out["a"][0] == 217.0
    assert out["a"][1] == "[[77.0,12.9],[77.002,12.9]]"  # middle point is collinear
    assert out["b"][1] == "[[77.01,12.9],[77.02,12.9]]"
