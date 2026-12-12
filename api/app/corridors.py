"""Named arterial corridors, as approximate waypoint polylines turned into H3 cells.

Why H3 cells instead of road geometry: corridor speeds come from the gold mart
`corridor_speed_hourly`, which is keyed by H3 resolution-8 cell (about 0.7 km2). Sampling each
corridor's polyline every ~150 m and collecting the cells it crosses gives the set of hexes to
average, with no road network or map-matching needed. The waypoints are hand-picked landmarks
(approximate, good to a few hundred metres), which is fine at this resolution.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from functools import cache

import h3

H3_RES = 8
SAMPLE_STEP_M = 150.0


@dataclass(frozen=True)
class Corridor:
    corridor_id: str
    name: str
    # (lat, lon) waypoints in travel order
    waypoints: tuple[tuple[float, float], ...]


CORRIDORS: dict[str, Corridor] = {
    c.corridor_id: c
    for c in (
        Corridor(
            "orr-east",
            "Outer Ring Road (Hebbal to Silk Board)",
            (
                (13.0358, 77.5970),  # Hebbal
                (13.0418, 77.6205),  # Nagawara
                (13.0285, 77.6390),  # Hennur Cross
                (13.0145, 77.6770),  # Ramamurthy Nagar
                (13.0040, 77.6880),  # KR Puram
                (12.9565, 77.7010),  # Marathahalli
                (12.9370, 77.6970),  # Kadubeesanahalli
                (12.9250, 77.6760),  # Bellandur
                (12.9210, 77.6550),  # Agara
                (12.9172, 77.6228),  # Silk Board
            ),
        ),
        Corridor(
            "hosur-road",
            "Hosur Road (Adugodi to Electronic City)",
            (
                (12.9430, 77.6100),  # Adugodi
                (12.9290, 77.6190),  # Madiwala
                (12.9172, 77.6228),  # Silk Board
                (12.9030, 77.6250),  # Bommanahalli
                (12.8900, 77.6380),  # Kudlu Gate
                (12.8452, 77.6602),  # Electronic City
            ),
        ),
        Corridor(
            "bellary-road",
            "Bellary Road (Mekhri Circle to Yelahanka)",
            (
                (13.0145, 77.5835),  # Mekhri Circle
                (13.0358, 77.5920),  # Hebbal flyover
                (13.0590, 77.5940),  # Kodigehalli
                (13.0780, 77.5960),  # Jakkur
                (13.1007, 77.5963),  # Yelahanka
            ),
        ),
        Corridor(
            "old-madras-road",
            "Old Madras Road (Halasuru to KR Puram)",
            (
                (12.9840, 77.6250),  # Halasuru
                (12.9910, 77.6520),  # Baiyappanahalli
                (13.0060, 77.6950),  # KR Puram
                (13.0200, 77.7300),  # Budigere Cross direction
            ),
        ),
        Corridor(
            "mysore-road",
            "Mysore Road (KR Market to Kengeri)",
            (
                (12.9600, 77.5750),  # KR Market
                (12.9520, 77.5390),  # Bapuji Nagar
                (12.9450, 77.5250),  # Nayandahalli
                (12.9140, 77.4850),  # Kengeri
            ),
        ),
    )
}


def _haversine_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6_371_000 * math.asin(math.sqrt(h))


def sample_polyline(
    waypoints: tuple[tuple[float, float], ...], step_m: float = SAMPLE_STEP_M
) -> list[tuple[float, float]]:
    """Points every ~step_m along the polyline (straight lines between waypoints)."""
    out: list[tuple[float, float]] = [waypoints[0]]
    for a, b in itertools.pairwise(waypoints):
        n = max(1, math.ceil(_haversine_m(a, b) / step_m))
        out.extend(
            (a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(1, n + 1)
        )
    return out


@cache
def corridor_cells(corridor_id: str) -> tuple[str, ...]:
    """Ordered, de-duplicated H3 cells the corridor passes through."""
    seen: dict[str, None] = {}
    for lat, lon in sample_polyline(CORRIDORS[corridor_id].waypoints):
        seen.setdefault(h3.latlng_to_cell(lat, lon, H3_RES), None)
    return tuple(seen)


def corridor_length_km(corridor_id: str) -> float:
    wp = CORRIDORS[corridor_id].waypoints
    return round(sum(_haversine_m(a, b) for a, b in itertools.pairwise(wp)) / 1000, 1)


def cell_boundary(cell: str) -> list[list[float]]:
    """Closed [lon, lat] ring for drawing a hexagon (GeoJSON order)."""
    ring = [[round(lon, 6), round(lat, 6)] for lat, lon in h3.cell_to_boundary(cell)]
    return [*ring, ring[0]]
