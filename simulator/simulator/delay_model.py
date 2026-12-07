"""How far behind (or ahead of) schedule a simulated bus runs.

Why: a bus that runs exactly to timetable produces no bunching, no stalls and no congestion,
so the streaming job would have nothing to detect. This model slows buses down the way
Bengaluru traffic does (peak hours, known choke points, rain), adds dwell-time variance at
stops and rare breakdowns. Bunching is not scripted: it emerges when a delayed bus is caught
by the next bus on the same route.

The model works on a *slowdown factor*: 1.0 means "on schedule", 1.5 means the bus covers
its scheduled path at two thirds of the planned rate. All randomness comes from a seeded
`numpy.random.Generator`, so a run is reproducible.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Peak windows (seconds since midnight, IST) from PROJECT_CONTEXT section 8.
MORNING_PEAK = (8 * 3600, 10 * 3600 + 1800)
EVENING_PEAK = (17 * 3600, 20 * 3600 + 1800)
# Timetables already assume typical traffic, so factors are *relative to the timetable*:
# peaks run a little slower than planned, the rest of the day lets late buses recover.
PEAK_FACTOR = 1.15
OFF_PEAK_FACTOR = 0.95
NIGHT_FACTOR = 0.85  # light traffic (22:00-06:00)
RAMP_S = 1800  # 30-minute ramp into and out of peaks so delays do not jump


@dataclass(frozen=True)
class Hotspot:
    """A congested junction or stretch, as a bounding box with its own slowdown."""

    name: str
    lat_min: float
    lat_max: float
    lon_min: float
    lon_max: float
    factor: float

    def contains(self, lat: float, lon: float) -> bool:
        return self.lat_min <= lat <= self.lat_max and self.lon_min <= lon <= self.lon_max


def _box(name: str, lat: float, lon: float, half_km: float, factor: float) -> Hotspot:
    dlat = half_km / 111.0
    dlon = half_km / (111.0 * float(np.cos(np.radians(lat))))
    return Hotspot(name, lat - dlat, lat + dlat, lon - dlon, lon + dlon, factor)


# Approximate boxes around well-known choke points; factors are judgement calls, documented
# so they can be tuned (see docs/decisions/0004-simulator-delay-model.md).
HOTSPOTS: tuple[Hotspot, ...] = (
    _box("Silk Board", 12.9177, 77.6238, 0.8, 1.9),
    _box("Hebbal", 13.0358, 77.5970, 0.8, 1.7),
    _box("KR Puram", 13.0076, 77.6950, 0.7, 1.7),
    _box("Marathahalli", 12.9569, 77.7011, 0.8, 1.6),
    _box("Tin Factory", 12.9970, 77.6700, 0.6, 1.7),
    _box("Majestic", 12.9767, 77.5713, 0.7, 1.5),
    _box("Hosur Road (Bommanahalli)", 12.9010, 77.6280, 1.0, 1.5),
    _box("ORR Bellandur", 12.9260, 77.6760, 1.2, 1.5),
)


@dataclass(frozen=True)
class DelayParams:
    """Tunable knobs; defaults give a believable weekday."""

    noise_sigma: float = 0.12  # log-normal tick-to-tick variation
    min_factor: float = 0.8  # never faster than 125 % of schedule
    max_factor: float = 4.0
    rain_per_mm: float = 0.03  # +3 % per mm/h of rain ...
    rain_cap_mm: float = 20.0  # ... capped at 20 mm/h (+60 %)
    dwell_mean_s: float = 6.0  # extra dwell at a stop, exponential
    breakdown_per_hour: float = 0.01  # chance a running bus breaks down in a given hour
    breakdown_min_s: float = 300.0  # 5 to 20 minutes, as the spec says
    breakdown_max_s: float = 1200.0


def peak_factor(time_of_day_s: float) -> float:
    """Slowdown from time of day alone, with linear ramps into and out of the peaks."""
    t = time_of_day_s % 86_400
    for start, end in (MORNING_PEAK, EVENING_PEAK):
        if start <= t <= end:
            ramp = min(t - start, end - t, RAMP_S) / RAMP_S
            return OFF_PEAK_FACTOR + (PEAK_FACTOR - OFF_PEAK_FACTOR) * ramp
    if t >= 22 * 3600 or t < 6 * 3600:
        return NIGHT_FACTOR
    return OFF_PEAK_FACTOR


def hotspot_factor(lat: float, lon: float, hotspots: tuple[Hotspot, ...] = HOTSPOTS) -> float:
    """Largest slowdown of any hotspot containing the point (1.0 when none)."""
    return max((h.factor for h in hotspots if h.contains(lat, lon)), default=1.0)


def find_hotspot(lat: float, lon: float, hotspots: tuple[Hotspot, ...] = HOTSPOTS) -> str | None:
    """Name of the hotspot at a point, for logs and tests."""
    hits = [h for h in hotspots if h.contains(lat, lon)]
    return max(hits, key=lambda h: h.factor).name if hits else None


class DelayModel:
    """Seeded source of slowdowns, dwell times and breakdowns."""

    def __init__(self, seed: int = 42, params: DelayParams | None = None) -> None:
        self.params = params or DelayParams()
        self.rng = np.random.default_rng(seed)

    def rain_factor(self, rain_mm_per_h: float) -> float:
        p = self.params
        return 1.0 + p.rain_per_mm * min(max(rain_mm_per_h, 0.0), p.rain_cap_mm)

    def slowdown(
        self, time_of_day_s: float, lat: float, lon: float, rain_mm_per_h: float = 0.0
    ) -> float:
        """Combined slowdown factor for one bus for one tick."""
        p = self.params
        base = (
            peak_factor(time_of_day_s) * hotspot_factor(lat, lon) * self.rain_factor(rain_mm_per_h)
        )
        noise = float(self.rng.lognormal(mean=0.0, sigma=p.noise_sigma))
        return float(np.clip(base * noise, p.min_factor, p.max_factor))

    def extra_dwell_s(self, peak: bool) -> float:
        """Extra seconds spent at a stop beyond the timetable (more boarding at peak)."""
        mean = self.params.dwell_mean_s * (1.6 if peak else 1.0)
        return float(self.rng.exponential(mean))

    def breakdown_duration_s(self, dt_s: float) -> float | None:
        """Return a stall duration if the bus breaks down during this tick, else None."""
        p = self.params
        if self.rng.random() < p.breakdown_per_hour * dt_s / 3600.0:
            return float(self.rng.uniform(p.breakdown_min_s, p.breakdown_max_s))
        return None

    def gps_jitter_deg(self, sigma_m: float = 4.0) -> tuple[float, float]:
        """Small GPS noise in degrees (about `sigma_m` metres)."""
        dlat, dlon = self.rng.normal(0.0, sigma_m / 111_000.0, size=2)
        return float(dlat), float(dlon)

    def occupancy(self, peak: bool) -> str:
        """GTFS-RT OccupancyStatus, busier at peak."""
        levels = (
            "MANY_SEATS_AVAILABLE",
            "FEW_SEATS_AVAILABLE",
            "STANDING_ROOM_ONLY",
            "CRUSHED_STANDING_ROOM_ONLY",
        )
        weights = (0.15, 0.25, 0.4, 0.2) if peak else (0.5, 0.3, 0.17, 0.03)
        return str(self.rng.choice(levels, p=weights))


def is_peak(time_of_day_s: float) -> bool:
    return peak_factor(time_of_day_s) > 1.0
