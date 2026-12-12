"""One simulated bus: where it is along its shape, given the timetable and its delay.

Why this design: each bus keeps a private *schedule clock* (`sched_t`), the timetable moment
it has actually reached. On time, it advances one second per simulated second; under a
slowdown factor f, it advances 1/f seconds. Position is then a pure lookup:

    sched_t --(stop times -> stop distances)--> distance along shape
            --(shape distances -> coordinates)--> lat, lon

Both steps are `np.interp`, so the bus always stays on the real road geometry, respects
scheduled dwell at stops, and `schedule_deviation_s = now - sched_t` is its delay.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from simulator.delay_model import DelayModel, is_peak
from simulator.gtfs_loader import FloatArray, Shape, Trip

STOP_RADIUS_M = 25.0  # within this distance of a stop the bus counts as "at" it
BEARING_LOOKAHEAD_M = 20.0
MAX_SPEED_KMPH = 60.0  # top speed a city bus reaches between stops


def build_schedule(trip: Trip) -> tuple[FloatArray, FloatArray]:
    """Piecewise-linear (time, distance) curve with flat segments for scheduled dwell."""
    times = np.empty(len(trip.arrival_s) * 2)
    dists = np.empty_like(times)
    times[0::2], times[1::2] = trip.arrival_s, trip.departure_s
    dists[0::2], dists[1::2] = trip.stop_dist_m, trip.stop_dist_m
    return np.maximum.accumulate(times), dists


def position_on_shape(shape: Shape, dist_m: float) -> tuple[float, float]:
    """Lat/lon at a distance along the shape (clamped to its ends)."""
    d = float(np.clip(dist_m, 0.0, shape.length_m))
    return float(np.interp(d, shape.dist_m, shape.lat)), float(
        np.interp(d, shape.dist_m, shape.lon)
    )


def initial_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compass bearing in degrees (0 = north, 90 = east) from point 1 to point 2."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def bearing_at(shape: Shape, dist_m: float) -> float:
    """Direction of travel at a point, from a short look-ahead along the shape."""
    a = min(dist_m, max(shape.length_m - BEARING_LOOKAHEAD_M, 0.0))
    lat1, lon1 = position_on_shape(shape, a)
    lat2, lon2 = position_on_shape(shape, a + BEARING_LOOKAHEAD_M)
    return initial_bearing(lat1, lon1, lat2, lon2)


@dataclass
class Vehicle:
    """Mutable state of one bus serving one trip."""

    vehicle_id: str
    trip: Trip
    shape: Shape
    sched_t: float
    service_day_offset_s: float = 0.0  # 86_400 for a trip from yesterday's service day
    hold_until_s: float = -math.inf  # dwelling or broken down until this time-of-day
    breakdown_until_s: float = -math.inf
    dist_m: float = 0.0
    speed_kmph: float = 0.0
    bearing: float = 0.0
    finished: bool = False
    _times: FloatArray = field(init=False, repr=False)
    _dists: FloatArray = field(init=False, repr=False)
    _next_stop_idx: int = field(init=False, default=0)
    _reached_idx: int = field(init=False, default=-1)  # last stop the bus has reached
    _now_s: float = field(init=False, default=0.0, repr=False)

    def __post_init__(self) -> None:
        self._times, self._dists = build_schedule(self.trip)
        self.sched_t = float(np.clip(self.sched_t, self.trip.start_s, self.trip.end_s))
        self.dist_m = self._dist_at(self.sched_t)
        self.bearing = bearing_at(self.shape, self.dist_m)
        self._next_stop_idx = self._stop_index_after(self.dist_m)
        self._reached_idx = self._reached_index(self.dist_m)

    # ------------------------------------------------------------------ geometry helpers
    def _dist_at(self, sched_t: float) -> float:
        return float(np.interp(sched_t, self._times, self._dists))

    def _stop_index_after(self, dist_m: float) -> int:
        """Index of the next stop at or ahead of `dist_m` (last stop if past the end)."""
        idx = int(np.searchsorted(self.trip.stop_dist_m, dist_m - STOP_RADIUS_M, side="left"))
        return min(idx, len(self.trip.stop_ids) - 1)

    def _reached_index(self, dist_m: float) -> int:
        """Index of the furthest stop within STOP_RADIUS_M behind or at `dist_m`."""
        return int(np.searchsorted(self.trip.stop_dist_m, dist_m + STOP_RADIUS_M, side="right")) - 1

    @property
    def is_broken_down(self) -> bool:
        return self._now_s < self.breakdown_until_s

    # ------------------------------------------------------------------ simulation
    def schedule_deviation_s(self, service_time_s: float) -> int:
        """Positive = late. Uses the trip's service-day clock (can exceed 24 h)."""
        return round(service_time_s - self.sched_t)

    def step(
        self,
        service_time_s: float,
        dt_s: float,
        model: DelayModel,
        rain_mm_per_h: float = 0.0,
        force_breakdown_s: float | None = None,
    ) -> None:
        """Advance the bus by `dt_s` simulated seconds ending at `service_time_s`."""
        self._now_s = service_time_s
        prev_dist = self.dist_m

        if force_breakdown_s:
            self.breakdown_until_s = service_time_s + force_breakdown_s
            self.hold_until_s = max(self.hold_until_s, self.breakdown_until_s)
        elif service_time_s >= self.hold_until_s:
            duration = model.breakdown_duration_s(dt_s)
            if duration:
                self.breakdown_until_s = service_time_s + duration
                self.hold_until_s = self.breakdown_until_s

        if service_time_s < self.hold_until_s:
            self.speed_kmph = 0.0
            return

        lat, lon = position_on_shape(self.shape, self.dist_m)
        tod = service_time_s % 86_400
        factor = model.slowdown(tod, lat, lon, rain_mm_per_h)
        self.sched_t = min(self.sched_t + dt_s / factor, self.trip.end_s)
        self.dist_m = max(self._dist_at(self.sched_t), prev_dist)
        # Some timetable segments in the unofficial feed imply impossible speeds (two stops
        # 3 km apart, one minute apart). Cap the bus at a realistic top speed instead; it
        # simply falls behind schedule there, as a real bus would.
        max_step = MAX_SPEED_KMPH / 3.6 * dt_s
        if self.dist_m - prev_dist > max_step:
            self.dist_m = prev_dist + max_step
            self.sched_t = float(np.interp(self.dist_m, self._dists, self._times))

        # Arriving at a new stop: add boarding-time variance on top of scheduled dwell.
        reached = self._reached_index(self.dist_m)
        if reached > self._reached_idx:
            self.hold_until_s = service_time_s + model.extra_dwell_s(is_peak(tod))
            self._reached_idx = reached
        self._next_stop_idx = self._stop_index_after(self.dist_m)

        moved = self.dist_m - prev_dist
        self.speed_kmph = round(moved / dt_s * 3.6, 1) if dt_s > 0 else 0.0
        if moved > 1.0:
            self.bearing = bearing_at(self.shape, self.dist_m)
        if self.sched_t >= self.trip.end_s and self.dist_m >= self.trip.stop_dist_m[-1] - 1.0:
            self.finished = True

    # ------------------------------------------------------------------ output
    def current_status(self) -> str:
        """GTFS-RT VehicleStopStatus."""
        gap = abs(self.trip.stop_dist_m[self._next_stop_idx] - self.dist_m)
        if gap <= STOP_RADIUS_M and self.speed_kmph < 3.0:
            return "STOPPED_AT"
        if gap <= 4 * STOP_RADIUS_M:
            return "INCOMING_AT"
        return "IN_TRANSIT_TO"

    def to_message(
        self, epoch_s: int, model: DelayModel, service_time_s: float
    ) -> dict[str, object]:
        """GTFS-Realtime VehiclePosition-like JSON (PROJECT_CONTEXT section 8)."""
        lat, lon = position_on_shape(self.shape, self.dist_m)
        jlat, jlon = model.gps_jitter_deg()
        tod = service_time_s % 86_400
        return {
            "vehicle_id": self.vehicle_id,
            "trip_id": self.trip.trip_id,
            "route_id": self.trip.route_id,
            "route_short_name": self.trip.route_short_name,
            "direction_id": self.trip.direction_id,
            "lat": round(lat + jlat, 6),
            "lon": round(lon + jlon, 6),
            "bearing": round(self.bearing, 1),
            "speed_kmph": self.speed_kmph,
            "current_stop_sequence": int(self.trip.stop_sequences[self._next_stop_idx]),
            "current_status": self.current_status(),
            "occupancy_status": model.occupancy(is_peak(tod)),
            "timestamp": int(epoch_s),
        }
