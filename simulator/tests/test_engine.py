"""Fleet selection, service days past midnight, bunching emergence, control messages."""

from __future__ import annotations

import json
from datetime import datetime

from simulator.control import Conditions
from simulator.engine import IST, Simulation
from simulator.gtfs_loader import Network
from simulator.producer import MemorySink

WEDNESDAY = datetime(2026, 12, 9, tzinfo=IST)
SATURDAY = datetime(2026, 12, 12, tzinfo=IST)


def at(day: datetime, hh: int, mm: int) -> float:
    return day.replace(hour=hh, minute=mm).timestamp()


def test_weekday_service_only(mini_network: Network) -> None:
    sim = Simulation(mini_network, at(WEDNESDAY, 7, 10))
    sim.tick()
    assert sim.vehicles == {}  # S3:t3 runs 07:00-07:30 but only on weekends
    sim = Simulation(mini_network, at(SATURDAY, 7, 10))
    msgs = sim.tick()
    assert [m["trip_id"] for m in msgs] == ["S3:t3"]


def test_after_midnight_trip_from_previous_service_day(mini_network: Network) -> None:
    # S2:t2 is scheduled 23:50 -> 24:10 on Tuesday's service day; at 00:02 Wednesday it runs.
    sim = Simulation(mini_network, at(WEDNESDAY, 0, 2))
    msgs = sim.tick()
    assert [m["trip_id"] for m in msgs] == ["S2:t2"]
    assert msgs[0]["direction_id"] == 1


def test_trip_retires_and_is_not_restarted(mini_network: Network) -> None:
    sim = Simulation(mini_network, at(WEDNESDAY, 9, 15))
    sim.tick()
    assert len(sim.vehicles) == 1
    for _ in range(120):  # 20 minutes is ample to finish a trip due at 09:20
        sim.tick()
    assert sim.vehicles == {}


def test_max_vehicles_budget(mini_network: Network) -> None:
    sim = Simulation(mini_network, at(SATURDAY, 9, 5), max_vehicles=0)
    assert sim.tick() == []


def test_messages_keyed_by_vehicle(mini_network: Network) -> None:
    sim = Simulation(mini_network, at(WEDNESDAY, 9, 5))
    sink = MemorySink()
    for _ in range(3):
        for m in sim.tick():
            sink.send(str(m["vehicle_id"]), m)
    keys = {k for k, _ in sink.messages}
    assert len(keys) == 1 and next(iter(keys)).startswith("KA57F")
    ts = [int(v["timestamp"]) for _, v in sink.messages]
    assert ts == sorted(ts) and ts[1] - ts[0] == 10


def test_breakdown_control_stalls_a_bus_on_the_route(mini_network: Network) -> None:
    sim = Simulation(mini_network, at(WEDNESDAY, 9, 5))
    sim.tick()
    cond = Conditions()
    assert cond.apply("breakdown", {"id": "b1", "route_short_name": "104", "duration_s": 600})
    msgs = sim.tick(cond)
    assert msgs[0]["speed_kmph"] == 0.0
    assert sim.stats().broken_down == 1


def test_control_messages() -> None:
    c = Conditions()
    assert c.apply_raw(b"rain", json.dumps({"rain_mm_per_h": 500}).encode())
    assert c.rain_mm_per_h == 100.0  # clamped
    assert c.apply("speedup", {"speedup": 20})
    assert c.speedup == 20
    assert not c.apply("speedup", {"oops": 1})
    assert not c.apply("unknown", {})
    assert not c.apply_raw(b"rain", b"not json")
    assert not c.apply("breakdown", {"id": "x"})  # needs a target
    assert c.apply("breakdown", {"id": "b1", "vehicle_id": "KA57F1000"})
    assert c.apply("breakdown", {"id": "b1", "vehicle_id": "KA57F1000"})  # replayed: once only
    assert len(c.take_breakdowns()) == 1
    assert c.take_breakdowns() == []
