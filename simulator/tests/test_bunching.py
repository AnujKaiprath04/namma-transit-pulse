"""Bunching is not scripted: it emerges when a delayed bus is caught by the next one."""

from __future__ import annotations

from simulator.gtfs_loader import Trip
from simulator.vehicle import Vehicle

from test_vehicle import straight_line_trip
from tests_sim_paths import FixedDelayModel


def shifted(trip: Trip, seconds: float, trip_id: str) -> Trip:
    return Trip(
        trip_id=trip_id, route_id=trip.route_id, route_short_name=trip.route_short_name,
        direction_id=trip.direction_id, shape_id=trip.shape_id, stop_ids=trip.stop_ids,
        stop_sequences=trip.stop_sequences, stop_dist_m=trip.stop_dist_m,
        arrival_s=trip.arrival_s + seconds, departure_s=trip.departure_s + seconds,
    )  # fmt: skip


def test_breakdown_makes_following_bus_catch_up() -> None:
    lead_trip, shape = straight_line_trip(n_stops=8, headway_s=180)
    follow_trip = shifted(lead_trip, 300, "T2")  # scheduled 5 minutes behind
    model = FixedDelayModel()
    t0 = lead_trip.start_s + 300
    lead = Vehicle("A", lead_trip, shape, sched_t=t0)
    follow = Vehicle("B", follow_trip, shape, sched_t=t0)
    gaps = []
    for i in range(1, 60):
        now = t0 + 10 * i
        lead.step(now, 10.0, model, force_breakdown_s=600 if i == 1 else None)
        follow.step(now, 10.0, model)
        gaps.append(lead.dist_m - follow.dist_m)
    assert gaps[0] > 1500  # normal spacing: ~5 minutes of travel
    assert min(gaps) < 300  # caught up: bunching detector threshold
    # Like real buses, the follower then overtakes the broken-down one.
    assert gaps[-1] < 0
