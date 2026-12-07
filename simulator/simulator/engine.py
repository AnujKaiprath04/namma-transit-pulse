"""The simulation clock and fleet: which trips are running now, and one tick of movement.

Why whole routes: picking 300 random trips out of ~4,000 running at peak would leave about one
bus per route, so bunching could never happen. Instead routes are ranked (stably, by hash, or
in the order given with `--routes`) and every running trip of the top routes is simulated
until the vehicle budget is used. Consecutive buses on a route then share the road and catch
each other up when one is delayed, which is exactly what the bunching detector looks for.

Service days: GTFS times are relative to the service day's midnight and can exceed 24:00, so
each vehicle remembers its service date; at 00:30 a trip scheduled for "24:30:00" yesterday
is still picked up.
"""

from __future__ import annotations

import logging
import zlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

import numpy as np

from simulator.control import BreakdownRequest, Conditions
from simulator.delay_model import DelayModel
from simulator.gtfs_loader import Network
from simulator.vehicle import Vehicle

log = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30), name="IST")
SECONDS_PER_DAY = 86_400
MAX_INITIAL_DELAY_S = 240.0


def stable_hash(text: str) -> int:
    """Process-independent hash (Python's `hash()` is salted per run)."""
    return zlib.crc32(text.encode())


def service_midnight_epoch(service_date: date) -> float:
    """Unix time of local (IST) midnight that starts `service_date`."""
    return datetime(service_date.year, service_date.month, service_date.day, tzinfo=IST).timestamp()


@dataclass(frozen=True)
class FleetStats:
    active: int
    broken_down: int
    avg_delay_s: float


class Simulation:
    """Owns the clock, the active vehicles and the delay model."""

    def __init__(
        self,
        network: Network,
        start_epoch_s: float,
        max_vehicles: int = 300,
        tick_s: float = 10.0,
        seed: int = 42,
        route_order: list[str] | None = None,
    ) -> None:
        self.network = network
        self.epoch_s = float(start_epoch_s)
        self.max_vehicles = max_vehicles
        self.tick_s = tick_s
        self.model = DelayModel(seed)
        self.vehicles: dict[str, Vehicle] = {}  # vehicle_id -> state
        self._vehicle_service_date: dict[str, date] = {}
        self._done: set[tuple[date, str]] = set()
        self._active_trips: set[tuple[date, str]] = set()

        trip_list = list(network.trips.values())
        route_ids = sorted({t.route_id for t in trip_list}, key=lambda r: (stable_hash(r), r))
        if route_order:
            wanted = {r: i for i, r in enumerate(route_order)}
            route_ids.sort(
                key=lambda r: wanted.get(r, wanted.get(self._short_name(r), len(wanted)))
            )
        rank = {r: i for i, r in enumerate(route_ids)}
        trip_list.sort(key=lambda t: (rank[t.route_id], t.start_s, t.trip_id))
        self._trips = trip_list
        self._starts = np.array([t.start_s for t in trip_list])
        self._ends = np.array([t.end_s for t in trip_list])

    def _short_name(self, route_id: str) -> str:
        for t in self.network.trips.values():
            if t.route_id == route_id:
                return t.route_short_name
        return route_id

    # ------------------------------------------------------------------ clock helpers
    @property
    def local_now(self) -> datetime:
        return datetime.fromtimestamp(self.epoch_s, IST)

    def service_time_s(self, service_date: date) -> float:
        return self.epoch_s - service_midnight_epoch(service_date)

    # ------------------------------------------------------------------ fleet
    def _candidates(self) -> list[tuple[date, int]]:
        """(service_date, trip index) for every trip scheduled to be running now."""
        today = self.local_now.date()
        out: list[tuple[date, int]] = []
        for service_date in (today, today - timedelta(days=1)):
            t = self.service_time_s(service_date)
            weekday = service_date.weekday()
            idx = np.nonzero((self._starts <= t) & (t < self._ends))[0]
            out.extend(
                (service_date, int(i))
                for i in idx
                if self.network.runs_on(self._trips[i].trip_id, weekday)
            )
        out.sort(key=lambda c: c[1])  # route rank order
        return out

    def _new_vehicle_id(self, trip_id: str) -> str:
        n = stable_hash(trip_id) % 9000 + 1000
        while f"KA57F{n}" in self.vehicles:
            n = n + 1 if n < 9999 else 1000
        return f"KA57F{n}"

    def spawn(self) -> int:
        """Start vehicles for scheduled trips until the budget is used; returns how many."""
        started = 0
        for service_date, i in self._candidates():
            if len(self.vehicles) >= self.max_vehicles:
                break
            trip = self._trips[i]
            key = (service_date, trip.trip_id)
            if key in self._done or key in self._active_trips:
                continue
            now = self.service_time_s(service_date)
            initial_delay = float(self.model.rng.uniform(0.0, MAX_INITIAL_DELAY_S))
            vid = self._new_vehicle_id(trip.trip_id)
            self.vehicles[vid] = Vehicle(
                vehicle_id=vid,
                trip=trip,
                shape=self.network.shapes[trip.shape_id],
                sched_t=now - initial_delay,
            )
            self._vehicle_service_date[vid] = service_date
            self._active_trips.add(key)
            started += 1
        return started

    def _breakdown_targets(self, requests: list[BreakdownRequest]) -> dict[str, float]:
        targets: dict[str, float] = {}
        for req in requests:
            if req.vehicle_id and req.vehicle_id in self.vehicles:
                targets[req.vehicle_id] = req.duration_s
                continue
            matches = sorted(
                vid
                for vid, v in self.vehicles.items()
                if v.trip.route_short_name == req.route_short_name and not v.is_broken_down
            )
            if matches:
                targets[matches[0]] = req.duration_s
            else:
                log.warning("Breakdown request %s matched no running bus", req.request_id)
        return targets

    # ------------------------------------------------------------------ tick
    def tick(self, conditions: Conditions | None = None) -> list[dict[str, Any]]:
        """Advance the clock by one tick and return one position message per bus."""
        conditions = conditions or Conditions()
        self.epoch_s += self.tick_s
        forced = self._breakdown_targets(conditions.take_breakdowns())

        for vid in list(self.vehicles):
            v = self.vehicles[vid]
            st = self.service_time_s(self._vehicle_service_date[vid])
            v.step(st, self.tick_s, self.model, conditions.rain_mm_per_h, forced.get(vid))
            if v.finished:
                key = (self._vehicle_service_date[vid], v.trip.trip_id)
                self._active_trips.discard(key)
                self._done.add(key)
                del self.vehicles[vid]
                del self._vehicle_service_date[vid]

        self.spawn()
        return [
            v.to_message(
                int(self.epoch_s), self.model, self.service_time_s(self._vehicle_service_date[vid])
            )
            for vid, v in self.vehicles.items()
        ]

    def stats(self) -> FleetStats:
        delays = [
            v.schedule_deviation_s(self.service_time_s(self._vehicle_service_date[vid]))
            for vid, v in self.vehicles.items()
        ]
        return FleetStats(
            active=len(self.vehicles),
            broken_down=sum(v.is_broken_down for v in self.vehicles.values()),
            avg_delay_s=float(np.mean(delays)) if delays else 0.0,
        )
