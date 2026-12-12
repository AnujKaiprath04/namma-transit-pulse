"""Live rules: validation, map-matching, schedule deviation, bunching, stalls, congestion."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from common.live_logic import (
    IST,
    ReferenceData,
    ShapeIndex,
    StallTracker,
    TripSchedule,
    congestion_alerts,
    detect_bunching,
    enrich,
    latest_per_vehicle,
    validate,
)

M_PER_DEG_LAT = 110_540.0
LAT0, LON0 = 12.95, 77.60
NINE_AM = datetime(2026, 12, 9, 9, 0, tzinfo=IST).timestamp()


def north_shape(length_m: float = 5000.0, step_m: float = 100.0) -> ShapeIndex:
    d = np.arange(0.0, length_m + step_m, step_m)
    return ShapeIndex(d, LAT0 + d / M_PER_DEG_LAT, np.full_like(d, LON0))


def ref_data() -> ReferenceData:
    # Trip T1 leaves 09:00 and covers 5 km in 25 min, stops every 1 km.
    stops = np.arange(0.0, 5001.0, 1000.0)
    times = 9 * 3600 + stops / 1000.0 * 300
    trips = {f"T{i}": TripSchedule("north", stops, times + (i - 1) * 600) for i in (1, 2, 3)} | {
        "NIGHT": TripSchedule("north", stops, 23 * 3600 + 55 * 60 + stops / 1000.0 * 300)
    }
    return ReferenceData(shapes={"north": north_shape()}, trips=trips)


def pos(
    vehicle: str, trip: str, dist_m: float, ts: float, speed: float = 15.0, **kw: object
) -> dict[str, object]:
    row: dict[str, object] = {
        "vehicle_id": vehicle, "trip_id": trip, "route_id": "R", "route_short_name": "500-D",
        "direction_id": 0, "lat": LAT0 + dist_m / M_PER_DEG_LAT, "lon": LON0, "bearing": 0.0,
        "speed_kmph": speed, "current_stop_sequence": 1, "current_status": "IN_TRANSIT_TO",
        "occupancy_status": "FEW_SEATS_AVAILABLE", "timestamp": int(ts),
    }  # fmt: skip
    row.update(kw)
    return row


def test_projection_on_and_off_the_line() -> None:
    shape = north_shape()
    d, off = shape.project(LAT0 + 1234.0 / M_PER_DEG_LAT, LON0)
    assert d == pytest.approx(1234.0, abs=1.0) and off < 1.0
    d, off = shape.project(LAT0 + 2000.0 / M_PER_DEG_LAT, LON0 + 0.001)  # ~108 m east
    assert d == pytest.approx(2000.0, abs=1.0) and off == pytest.approx(108.5, abs=2.0)


def test_projection_hint_resolves_loops() -> None:
    # Out-and-back shape: the same point is 1 km and 3 km along it.
    d = np.arange(0.0, 4001.0, 100.0)
    lat = LAT0 + np.where(d <= 2000, d, 4000 - d) / M_PER_DEG_LAT
    shape = ShapeIndex(d, lat, np.full_like(d, LON0))
    p = LAT0 + 1000.0 / M_PER_DEG_LAT
    assert shape.project(p, LON0, hint_m=900.0)[0] == pytest.approx(1000.0, abs=1.0)
    assert shape.project(p, LON0, hint_m=2900.0)[0] == pytest.approx(3000.0, abs=1.0)


def test_schedule_deviation_including_after_midnight() -> None:
    ref = ref_data()
    assert ref.trips["T1"].deviation_s(1000.0, 9 * 3600 + 420) == 120  # due 09:05, seen 09:07
    assert ref.trips["T1"].deviation_s(1000.0, 9 * 3600 + 240) == -60  # early
    # Due 24:00 (service day), seen at 00:02 local: 2 minutes late, not 24 hours early.
    assert ref.trips["NIGHT"].deviation_s(1000.0, 120) == 120


def test_validate_reasons() -> None:
    df = pd.DataFrame(
        [
            pos("A", "T1", 0, NINE_AM),
            pos("B", "T1", 0, NINE_AM, lat=19.07),  # Mumbai
            pos("C", "T1", 0, NINE_AM, speed=140.0),
            pos("", "T1", 0, NINE_AM),
            pos("E", "T1", 0, NINE_AM + 3600),
        ]
    )
    assert validate(df, now_epoch_s=NINE_AM).tolist()[-1] == ""  # simulator may run ahead
    assert validate(df, now_epoch_s=NINE_AM, max_future_s=300).tolist() == [
        "", "outside_service_area", "bad_speed", "missing_vehicle_id", "timestamp_in_future",
    ]  # fmt: skip


def test_enrich_matches_and_flags() -> None:
    df = pd.DataFrame(
        [
            pos("A", "T1", 1000.0, NINE_AM + 420),
            pos("B", "UNKNOWN", 1000.0, NINE_AM),
            pos("C", "T1", 2000.0, NINE_AM, lon=LON0 + 0.003),  # ~325 m off the road
        ]
    )
    out = enrich(df, ref_data())
    a, b, c = (out.iloc[i] for i in range(3))
    assert a.matched_trip and a.dist_along_shape_m == pytest.approx(1000.0, abs=1.0)
    assert a.schedule_deviation_s == 120 and bool(a.near_stop)
    assert not b.matched_trip and pd.isna(b.schedule_deviation_s)
    assert bool(c.off_route)
    assert all(isinstance(h, str) and len(h) == 15 for h in out["h3_cell"])


def test_latest_per_vehicle() -> None:
    df = pd.DataFrame([pos("A", "T1", 100, NINE_AM + 10), pos("A", "T1", 50, NINE_AM)])
    assert latest_per_vehicle(df)["timestamp"].tolist() == [int(NINE_AM + 10)]


def test_bunching_detected_once_per_cooldown() -> None:
    ref = ref_data()
    batch = enrich(
        pd.DataFrame(
            [
                pos("A", "T1", 2000.0, NINE_AM),
                pos("B", "T2", 1850.0, NINE_AM),  # 150 m behind A
                pos("C", "T3", 600.0, NINE_AM),  # far behind
            ]
        ),
        ref,
    )
    alerts = detect_bunching(batch, ref)
    assert len(alerts) == 1
    a = alerts[0]
    assert a["alert_type"] == "bunching" and a["vehicle_ids"] == ["A", "B"]
    assert a["details"]["gap_m"] == pytest.approx(150.0, abs=2.0)
    later = enrich(batch.assign(timestamp=batch["timestamp"] + 60), ref)
    assert detect_bunching(later, ref)[0]["alert_id"] == a["alert_id"]  # same 10-min bucket


def test_no_bunching_at_terminal_or_across_directions() -> None:
    ref = ref_data()
    at_start = enrich(
        pd.DataFrame([pos("A", "T1", 100, NINE_AM), pos("B", "T2", 50, NINE_AM)]), ref
    )
    assert detect_bunching(at_start, ref) == []
    opposite = enrich(
        pd.DataFrame(
            [pos("A", "T1", 2000, NINE_AM), pos("B", "T2", 1900, NINE_AM, direction_id=1)]
        ),
        ref,
    )
    assert detect_bunching(opposite, ref) == []


def test_stall_needs_five_minutes_away_from_stop() -> None:
    ref = ref_data()
    tracker = StallTracker()
    alerts = []
    for minute in range(0, 8):
        batch = enrich(
            pd.DataFrame(
                [
                    pos("S", "T1", 1500.0, NINE_AM + 60 * minute, speed=0.0),  # between stops
                    pos("D", "T1", 2000.0, NINE_AM + 60 * minute, speed=0.0),  # dwelling at stop
                ]
            ),
            ref,
        )
        alerts = tracker.update(batch)
        if minute <= 5:
            assert alerts == []
    assert [a["vehicle_ids"] for a in alerts] == [["S"]]
    assert alerts[0]["details"]["stalled_for_s"] == 420
    moving = enrich(pd.DataFrame([pos("S", "T1", 1600.0, NINE_AM + 600, speed=12.0)]), ref)
    assert tracker.update(moving) == [] and "S" not in tracker.stopped_since


def test_congestion_thresholds() -> None:
    windows = pd.DataFrame(
        {
            "h3_cell": ["8860145b4bfffff", "8860145b4bfffff", "8860145b4bfffff"],
            "window_start": pd.to_datetime(
                ["2026-12-09 03:30", "2026-12-09 03:35", "2026-12-09 03:40"], utc=True
            ),
            "window_end": pd.to_datetime(
                ["2026-12-09 03:35", "2026-12-09 03:40", "2026-12-09 03:45"], utc=True
            ),
            "avg_speed_kmph": [5.0, 5.0, 12.0],
            "vehicles": [4, 2, 6],
        }
    )
    alerts = congestion_alerts(windows)
    assert len(alerts) == 1
    assert alerts[0]["alert_type"] == "congestion" and alerts[0]["details"]["vehicles"] == 4
    assert 12.9 < alerts[0]["lat"] < 13.1
    assert alerts[0]["event_ts"].isoformat().startswith("2026-12-09T03:35")


def test_congestion_naive_windows_are_ist() -> None:
    """Spark's toPandas gives naive IST wall times; they must not be read as UTC."""
    windows = pd.DataFrame(
        {
            "h3_cell": ["8860145b4bfffff"],
            "window_start": pd.to_datetime(["2026-12-09 09:00"]),
            "window_end": pd.to_datetime(["2026-12-09 09:05"]),
            "avg_speed_kmph": [5.0],
            "vehicles": [4],
        }
    )
    a = congestion_alerts(windows)[0]
    assert a["event_ts"].astimezone(UTC).isoformat().startswith("2026-12-09T03:35")
    assert a["details"]["window_start"] == "2026-12-09T09:00:00+05:30"
