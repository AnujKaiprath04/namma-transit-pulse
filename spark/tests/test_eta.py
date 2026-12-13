"""ETA model: stop crossing times, the segment mart, the split, baselines and training."""

from __future__ import annotations

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest
from pyspark.sql import SparkSession
from pyspark.sql import types as T

from common.eta import FEATURES, day_type, service_class_code, stop_crossing_times, valid_segment
from common.live_logic import IST
from jobs.eta_features import build_segment_travel_times, segments_for_run
from jobs.train_eta import (
    historical_baseline,
    horizon_windows,
    time_split,
    timetable_baseline,
    train,
)

NINE_AM = datetime(2026, 12, 14, 9, 0, tzinfo=IST).timestamp()  # a Monday


# --- crossing times -------------------------------------------------------------------------


def test_crossing_times_interpolate_between_pings() -> None:
    # 10 m/s from t=0: stop at 250 m is passed at 25 s.
    t = np.arange(0, 101, 10.0)
    d = t * 10
    out = stop_crossing_times(d, t, [0.0, 250.0, 1000.0])
    assert out.tolist() == pytest.approx([0.0, 25.0, 100.0])


def test_crossing_times_nan_outside_the_trace_and_unsorted_input() -> None:
    t = np.array([30.0, 10.0, 20.0])
    d = np.array([300.0, 100.0, 200.0])
    out = stop_crossing_times(d, t, [50.0, 150.0, 400.0])
    assert np.isnan(out[0]) and np.isnan(out[2])
    assert out[1] == pytest.approx(15.0)


def test_crossing_times_use_arrival_not_departure_at_dwell() -> None:
    # Bus reaches 100 m at t=10, waits until t=40, then moves on; a noisy ping steps back.
    t = np.array([0.0, 10.0, 20.0, 30.0, 40.0, 50.0])
    d = np.array([0.0, 100.0, 100.0, 97.0, 100.0, 200.0])
    out = stop_crossing_times(d, t, [100.0, 150.0])
    assert out[0] == pytest.approx(10.0)
    assert out[1] == pytest.approx(45.0)


def test_crossing_times_edge_cases() -> None:
    assert np.isnan(stop_crossing_times([5.0], [1.0], [5.0])).all()  # one ping times nothing
    # A stop exactly at the first ping was passed then; a parked bus passes nothing further.
    assert stop_crossing_times([5.0, 5.0], [1.0, 2.0], [5.0, 6.0]).tolist()[0] == 1.0
    assert np.isnan(stop_crossing_times([5.0, 5.0], [1.0, 2.0], [5.0, 6.0])[1])


@pytest.mark.parametrize(
    ("length", "travel", "ok"),
    [(500, 60, True), (10, 60, False), (500, 0, False), (500, 4000, False), (2000, 60, False)],
)
def test_valid_segment(length: float, travel: float, ok: bool) -> None:
    assert valid_segment(length, travel) is ok


def test_day_type() -> None:
    assert [day_type(d) for d in range(1, 8)] == [0, 0, 0, 0, 0, 1, 2]


def test_service_class_codes_are_stable() -> None:
    assert service_class_code("Ordinary") == 0
    assert service_class_code("Vayu Vajra") == 5
    assert service_class_code(None) == -1
    assert service_class_code("Hovercraft") == -1


# --- segment mart ---------------------------------------------------------------------------


def trip_stops() -> pd.DataFrame:
    # Three stops 600 m apart, timetabled 120 s per segment.
    return pd.DataFrame(
        {
            "stop_sequence": [1, 2, 3],
            "stop_id": ["A", "B", "C"],
            "dist_m": [0.0, 600.0, 1200.0],
            "arrival_s": [32400, 32520, 32640],
            "lat": [12.90, 12.91, 12.92],
            "lon": [77.60, 77.60, 77.60],
        }
    )


def pings(speed_mps: float = 5.0, delay_s: float = 60.0) -> pd.DataFrame:
    t = np.arange(0, 241, 10.0)
    return pd.DataFrame(
        {"epoch_s": NINE_AM + t, "dist_m": t * speed_mps, "deviation_s": np.full(t.shape, delay_s)}
    )


def test_segments_for_run_builds_feature_rows() -> None:
    seg = segments_for_run(pings(), trip_stops(), service_code=3)
    assert len(seg) == 2
    first = seg.iloc[0]
    assert first["travel_s"] == pytest.approx(120.0)
    assert first["seg_length_m"] == pytest.approx(600.0)
    assert first["sched_s"] == 120.0
    assert first["hour"] == 9 and first["weekday"] == 1 and first["day_type"] == 0  # IST
    assert first["seq_frac"] == 0.0 and seg.iloc[1]["seq_frac"] == 0.5
    assert first["mid_lat"] == pytest.approx(12.905)
    assert first["service_class_code"] == 3
    assert first["entry_delay_s"] == 60.0
    assert set(FEATURES) <= set(seg.columns)


def test_segments_for_run_skips_untimed_and_implausible_segments() -> None:
    # The trace stops at 900 m: only A -> B is covered.
    seg = segments_for_run(pings()[pings()["dist_m"] <= 900], trip_stops(), 0)
    assert seg["from_stop_id"].tolist() == ["A"]
    # 600 m in 10 s is 216 km/h: dropped.
    assert segments_for_run(pings(speed_mps=60.0), trip_stops(), 0).empty


@pytest.mark.spark
def test_build_segment_travel_times_on_spark(spark: SparkSession) -> None:
    p = pings()
    gps = spark.createDataFrame(
        [
            (
                "KA01",
                "T1",
                "R1",
                0,
                date(2026, 12, 14),
                datetime.fromtimestamp(row.epoch_s, IST),
                float(row.dist_m),
                int(row.deviation_s),
                True,
                False,
            )
            for row in p.itertuples()
        ],
        "vehicle_id string, trip_id string, route_id string, direction_id int, event_date date, "
        "event_ts timestamp, dist_along_shape_m double, schedule_deviation_s int, "
        "matched_trip boolean, off_route boolean",
    )
    st = trip_stops()
    stop_times = spark.createDataFrame(
        [
            ("T1", int(r.stop_sequence), r.stop_id, float(r.dist_m), int(r.arrival_s))
            for r in st.itertuples()
        ],
        "trip_id string, stop_sequence int, stop_id string, shape_dist_m double, arrival_s int",
    )
    stops = spark.createDataFrame(
        [(r.stop_id, float(r.lat), float(r.lon)) for r in st.itertuples()],
        "stop_id string, stop_lat double, stop_lon double",
    )
    routes = spark.createDataFrame(
        [("R1", "Vajra")],
        T.StructType(
            [
                T.StructField("route_id", T.StringType()),
                T.StructField("service_class", T.StringType()),
            ]
        ),
    )
    out = (
        build_segment_travel_times(spark, gps, stop_times, stops, routes)
        .orderBy("from_seq")
        .collect()
    )
    assert [r["from_stop_id"] for r in out] == ["A", "B"]
    assert out[0]["service_class_code"] == 3
    assert out[0]["travel_s"] == pytest.approx(120.0)
    assert out[0]["service_date"] == date(2026, 12, 14)


# --- training -------------------------------------------------------------------------------


def synthetic_mart(n_runs: int = 400, seed: int = 0) -> pd.DataFrame:
    """Two routes, 12 segments each; peak hours are 1.6x slower, Vajra a bit faster.

    The timetable ignores all of that, so a model that learns it must beat the timetable.
    """
    rng = np.random.default_rng(seed)
    rows = []
    for run in range(n_runs):
        route = "R1" if run % 2 else "R2"
        hour = 6 + (run * 7) % 16
        start = NINE_AM + run * 600.0
        delay = rng.normal(0, 120)
        t = start
        for k in range(12):
            length = 400.0 + 50 * k
            sched = length / (20 / 3.6)
            peak = 1.6 if hour in (8, 9, 10, 17, 18, 19) else 1.0
            klass = 3 if route == "R1" else 0
            travel = sched * peak * (0.9 if klass == 3 else 1.0) * rng.lognormal(0, 0.1)
            rows.append(
                {
                    "route_id": route,
                    "direction_id": 0,
                    "trip_id": f"T{run}",
                    "vehicle_id": f"V{run % 40}",
                    "service_date": date(2026, 12, 14),
                    "from_seq": k + 1,
                    "to_seq": k + 2,
                    "entry_epoch_s": t,
                    "travel_s": travel,
                    "seg_length_m": length,
                    "sched_s": sched,
                    "hour": hour,
                    "weekday": 1,
                    "day_type": 0,
                    "seq_frac": k / 12,
                    "mid_lat": 12.9 + k * 0.001,
                    "mid_lon": 77.6,
                    "service_class_code": klass,
                    "entry_delay_s": delay,
                }
            )
            t += travel
    return pd.DataFrame(rows)


def test_time_split_never_tests_on_the_past() -> None:
    df = synthetic_mart(50)
    tr, va, te = time_split(df)
    assert len(tr) + len(va) + len(te) == len(df)
    assert tr["entry_epoch_s"].max() <= va["entry_epoch_s"].min()
    assert va["entry_epoch_s"].max() <= te["entry_epoch_s"].min()
    assert len(te) == pytest.approx(0.2 * len(df), abs=1)


def test_timetable_baseline_falls_back_to_typical_speed() -> None:
    df = pd.DataFrame({"seg_length_m": [500.0, 500.0], "sched_s": [90.0, 0.0]})
    assert timetable_baseline(df, 18.0).tolist() == pytest.approx([90.0, 100.0])


def test_historical_baseline_falls_back_from_hour_to_segment_to_timetable() -> None:
    train_df = pd.DataFrame(
        {
            "route_id": ["R1", "R1", "R1"],
            "direction_id": [0, 0, 0],
            "from_seq": [1, 1, 2],
            "hour": [9, 10, 9],
            "travel_s": [100.0, 200.0, 50.0],
        }
    )
    df = pd.DataFrame(
        {
            "route_id": ["R1", "R1", "R9"],
            "direction_id": [0, 0, 0],
            "from_seq": [1, 1, 1],
            "hour": [9, 11, 9],
        }
    )
    pred = historical_baseline(train_df, df, np.array([7.0, 7.0, 7.0]))
    assert pred.tolist() == [100.0, 150.0, 7.0]


def test_horizon_windows_freeze_features_at_the_origin() -> None:
    df = synthetic_mart(1)
    w = horizon_windows(df)
    # 12 consecutive segments: 12 one-stop, 10 three-stop, 8 five-stop, 3 ten-stop windows.
    counts = w.groupby("horizon")["window_id"].nunique().to_dict()
    assert counts == {1: 12, 3: 10, 5: 8, 10: 3}
    one = w[w["window_id"] == w.loc[w["horizon"] == 10, "window_id"].iloc[-1]]
    assert one["from_seq"].tolist() == list(range(3, 13))
    assert one["entry_delay_s"].nunique() == 1


def test_horizon_windows_do_not_bridge_gaps() -> None:
    df = synthetic_mart(1)
    w = horizon_windows(df[df["from_seq"] != 6])  # segment 6 -> 7 untimed
    assert set(w.loc[w["horizon"] == 10, "window_id"]) == set()


def test_train_learns_what_the_timetable_misses() -> None:
    booster, metrics = train(synthetic_mart())
    seg = metrics["segment"]
    assert seg["xgboost"]["mae_s"] < seg["timetable"]["mae_s"]
    assert (
        metrics["horizon"]["xgboost"]["mae_10_stops_s"]
        < metrics["horizon"]["timetable"]["mae_10_stops_s"]
    )
    assert set(metrics["feature_importance"]) == set(FEATURES)
    assert booster.feature_names == FEATURES
