"""Interpolation along the shape, bearing, delay, dwell and breakdowns for one bus."""

from __future__ import annotations

import numpy as np
import pytest

from simulator.gtfs_loader import Network, Shape, Trip
from simulator.vehicle import (
    MAX_SPEED_KMPH,
    Vehicle,
    bearing_at,
    initial_bearing,
    position_on_shape,
)

from tests_sim_paths import FixedDelayModel

H = 3600


def straight_line_trip(
    n_stops: int = 5, spacing_m: float = 1000.0, headway_s: float = 180.0
) -> tuple[Trip, Shape]:
    """A due-north route with evenly spaced stops, `headway_s` between stops, no dwell."""
    deg_per_m = 1 / 111_195.0
    dist = np.arange(n_stops, dtype=np.float64) * spacing_m
    shape = Shape(
        "north",
        dist.astype(float),
        np.asarray(12.90 + dist * deg_per_m, dtype=np.float64),
        np.full(n_stops, 77.60),
    )
    times = 9 * H + np.arange(n_stops) * headway_s
    trip = Trip(
        trip_id="T", route_id="R", route_short_name="1", direction_id=0, shape_id="north",
        stop_ids=tuple(f"s{i}" for i in range(n_stops)),
        stop_sequences=np.arange(1, n_stops + 1),
        stop_dist_m=dist.astype(float),
        arrival_s=times.astype(float), departure_s=times.astype(float),
    )  # fmt: skip
    return trip, shape


def test_position_at_scheduled_stop_time_is_the_stop(mini_network: Network) -> None:
    trip = mini_network.trips["S1:t1"]
    shape = mini_network.shapes["S1"]
    v = Vehicle("V", trip, shape, sched_t=9 * H + 600)  # 09:10, due at stop B
    assert position_on_shape(shape, v.dist_m) == pytest.approx((12.98, 77.59), abs=1e-6)


def test_position_halfway_between_stops(mini_network: Network) -> None:
    trip = mini_network.trips["S1:t1"]
    v = Vehicle("V", trip, mini_network.shapes["S1"], sched_t=9 * H + 300)
    assert v.dist_m == pytest.approx(556.0)
    lat, _ = position_on_shape(v.shape, v.dist_m)
    assert lat == pytest.approx(12.975, abs=1e-4)


def test_sched_t_is_clamped_to_trip(mini_network: Network) -> None:
    trip = mini_network.trips["S1:t1"]
    early = Vehicle("V", trip, mini_network.shapes["S1"], sched_t=0)
    assert early.sched_t == trip.start_s and early.dist_m == 0.0


def test_bearings() -> None:
    assert initial_bearing(12.97, 77.59, 12.98, 77.59) == pytest.approx(0.0, abs=0.01)
    assert initial_bearing(12.97, 77.59, 12.97, 77.60) == pytest.approx(90.0, abs=0.1)
    assert initial_bearing(12.98, 77.59, 12.97, 77.59) == pytest.approx(180.0, abs=0.01)
    _, shape = straight_line_trip()
    assert bearing_at(shape, 3999.0) == pytest.approx(0.0, abs=0.01)  # near the end still works


def test_on_time_bus_keeps_schedule() -> None:
    trip, shape = straight_line_trip()
    v = Vehicle("V", trip, shape, sched_t=trip.start_s)
    model = FixedDelayModel(factor=1.0)
    for i in range(1, 19):  # 180 s
        v.step(trip.start_s + 10 * i, 10.0, model)
    assert v.schedule_deviation_s(trip.start_s + 180) == 0
    assert v.dist_m == pytest.approx(1000.0)
    assert v.speed_kmph == pytest.approx(20.0)  # 1 km per 3 min


def test_slowdown_builds_delay() -> None:
    trip, shape = straight_line_trip()
    v = Vehicle("V", trip, shape, sched_t=trip.start_s)
    model = FixedDelayModel(factor=2.0)
    for i in range(1, 37):  # 360 s at half speed
        v.step(trip.start_s + 10 * i, 10.0, model)
    assert v.schedule_deviation_s(trip.start_s + 360) == 180
    assert v.dist_m == pytest.approx(1000.0)


def test_extra_dwell_holds_bus_at_stop() -> None:
    trip, shape = straight_line_trip()
    v = Vehicle("V", trip, shape, sched_t=trip.start_s + 170)  # 10 s before stop 1
    model = FixedDelayModel(factor=1.0, dwell_s=30.0)
    v.step(trip.start_s + 180, 10.0, model)  # reaches stop 1
    assert v.dist_m == pytest.approx(1000.0)
    v.step(trip.start_s + 190, 10.0, model)
    assert v.speed_kmph == 0.0 and v.current_status() == "STOPPED_AT"
    for t in (200, 210, 220):
        v.step(trip.start_s + t, 10.0, model)
    assert v.dist_m > 1000.0


def test_forced_breakdown_stalls_then_recovers() -> None:
    trip, shape = straight_line_trip()
    v = Vehicle("V", trip, shape, sched_t=trip.start_s + 60)
    model = FixedDelayModel()
    v.step(trip.start_s + 70, 10.0, model, force_breakdown_s=300)
    pos = v.dist_m
    for t in range(80, 370, 10):
        v.step(trip.start_s + t, 10.0, model)
        assert v.speed_kmph == 0.0 and v.dist_m == pos and v.is_broken_down
    v.step(trip.start_s + 380, 10.0, model)
    assert v.dist_m > pos and not v.is_broken_down


def test_finishes_at_last_stop() -> None:
    trip, shape = straight_line_trip(n_stops=2)
    v = Vehicle("V", trip, shape, sched_t=trip.start_s)
    model = FixedDelayModel()
    for i in range(1, 20):
        v.step(trip.start_s + 10 * i, 10.0, model)
    assert v.finished


def test_message_matches_spec_schema(mini_network: Network) -> None:
    v = Vehicle("KA57F1234", mini_network.trips["S1:t1"], mini_network.shapes["S1"], 9 * H + 300)
    msg = v.to_message(1_765_103_400, FixedDelayModel(), 9 * H + 300)
    assert set(msg) == {
        "vehicle_id", "trip_id", "route_id", "route_short_name", "direction_id", "lat", "lon",
        "bearing", "speed_kmph", "current_stop_sequence", "current_status", "occupancy_status",
        "timestamp",
    }  # fmt: skip
    assert msg["route_short_name"] == "104"
    assert msg["current_stop_sequence"] == 2
    lat = msg["lat"]
    assert isinstance(lat, float) and abs(lat - 12.975) < 0.001  # within GPS jitter


def test_impossible_timetable_speed_is_capped() -> None:
    # 3 km between stops scheduled one minute apart would be 180 km/h.
    trip, shape = straight_line_trip(n_stops=3, spacing_m=3000.0, headway_s=60.0)
    v = Vehicle("V", trip, shape, sched_t=trip.start_s)
    model = FixedDelayModel()
    for i in range(1, 7):
        v.step(trip.start_s + 10 * i, 10.0, model)
        assert v.speed_kmph <= MAX_SPEED_KMPH + 0.1
    assert v.dist_m == pytest.approx(1000.0, abs=1.0)  # 60 km/h for 60 s
    assert v.schedule_deviation_s(trip.start_s + 60) > 0  # now running late
