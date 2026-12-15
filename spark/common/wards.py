"""BBMP wards: parsing the boundary GeoJSON and finding which ward a stop is in.

Why plain numpy and no GIS library: 198 ward polygons and 10,000 stops is a few million
point-in-polygon tests after a bounding-box filter, well under a second, and the Spark image
stays free of GEOS/PROJ. Coordinates stay in degrees: at Bengaluru's size the even-odd rule
does not care about projection, and areas come from the source (or a local metre projection).

Source: DataMeet Municipal_Spatial_Data, ``Bangalore/BBMP_oldWards.geojson``: the 198 wards of
the 2010 delimitation with Census 2011 population (CC BY-SA 2.5 India). The 2022 delimitation
(243 wards) has no population attached, so it cannot answer "stops per resident".
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import numpy.typing as npt

DEFAULT_WARDS_URL = (
    "https://raw.githubusercontent.com/datameet/Municipal_Spatial_Data/master/"
    "Bangalore/BBMP_oldWards.geojson"
)

# One polygon: an outer ring followed by any holes, each an (n, 2) array of lon, lat.
Polygon = list[npt.NDArray[np.float64]]


@dataclass(frozen=True)
class Ward:
    ward_no: int
    ward_name: str
    assembly_constituency: str | None
    population: int
    area_sq_km: float
    centroid_lat: float
    centroid_lon: float
    polygons: list[Polygon] = field(repr=False)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        """min lon, min lat, max lon, max lat."""
        rings = np.vstack([p[0] for p in self.polygons])
        return (
            float(rings[:, 0].min()),
            float(rings[:, 1].min()),
            float(rings[:, 0].max()),
            float(rings[:, 1].max()),
        )

    def geometry_json(self) -> str:
        """GeoJSON MultiPolygon of this ward, as it came in."""
        coords = [[ring.tolist() for ring in poly] for poly in self.polygons]
        return json.dumps({"type": "MultiPolygon", "coordinates": coords}, separators=(",", ":"))


def _polygons(geometry: dict[str, Any]) -> list[Polygon]:
    kind = geometry.get("type")
    coords = geometry.get("coordinates") or []
    if kind == "Polygon":
        parts = [coords]
    elif kind == "MultiPolygon":
        parts = coords
    else:
        raise ValueError(f"unsupported ward geometry {kind!r}")
    out: list[Polygon] = []
    for part in parts:
        rings = [np.asarray(r, dtype=float)[:, :2] for r in part if len(r) >= 4]
        if rings:
            out.append(rings)
    if not out:
        raise ValueError("ward geometry has no rings")
    return out


def ring_area_sq_km(ring: npt.NDArray[np.float64]) -> float:
    """Area of one ring (shoelace on a local equirectangular projection)."""
    lat0 = math.radians(float(ring[:, 1].mean()))
    x = ring[:, 0] * 111.320 * math.cos(lat0)
    y = ring[:, 1] * 110.540
    return abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))) / 2


def parse_wards(collection: dict[str, Any]) -> list[Ward]:
    """Wards from the DataMeet FeatureCollection; raises on anything unexpected."""
    if collection.get("type") != "FeatureCollection":
        raise ValueError("expected a GeoJSON FeatureCollection")
    wards = []
    for feature in collection.get("features") or []:
        props = feature.get("properties") or {}
        polygons = _polygons(feature.get("geometry") or {})
        area = props.get("AREA_SQ_KM")
        if area is None:
            area = sum(
                ring_area_sq_km(p[0]) - sum(ring_area_sq_km(h) for h in p[1:]) for p in polygons
            )
        outer = np.vstack([p[0] for p in polygons])
        wards.append(
            Ward(
                ward_no=int(props["WARD_NO"]),
                ward_name=str(props["WARD_NAME"]).strip(),
                assembly_constituency=(str(props["ASS_CONST1"]).strip() or None)
                if props.get("ASS_CONST1")
                else None,
                population=int(props["POP_TOTAL"]),
                area_sq_km=round(float(area), 3),
                centroid_lat=float(props.get("LAT") or outer[:, 1].mean()),
                centroid_lon=float(props.get("LON") or outer[:, 0].mean()),
                polygons=polygons,
            )
        )
    numbers = [w.ward_no for w in wards]
    if len(set(numbers)) != len(numbers):
        raise ValueError("duplicate ward numbers in the boundary file")
    return wards


def points_in_ring(
    lon: npt.NDArray[np.float64], lat: npt.NDArray[np.float64], ring: npt.NDArray[np.float64]
) -> npt.NDArray[np.bool_]:
    """Even-odd rule: is each point inside the ring?"""
    x0, y0 = ring[:, 0], ring[:, 1]
    x1, y1 = np.roll(x0, -1), np.roll(y0, -1)
    inside = np.zeros(lon.shape, dtype=bool)
    for ax, ay, bx, by in zip(x0, y0, x1, y1, strict=True):
        crosses = (ay > lat) != (by > lat)
        if not crosses.any():
            continue
        with np.errstate(divide="ignore", invalid="ignore"):
            x_at = ax + (lat - ay) * (bx - ax) / (by - ay)
        inside ^= crosses & (lon < x_at)
    return inside


def points_in_ward(
    lon: npt.NDArray[np.float64], lat: npt.NDArray[np.float64], ward: Ward
) -> npt.NDArray[np.bool_]:
    inside = np.zeros(lon.shape, dtype=bool)
    for outer, *holes in ward.polygons:
        hit = points_in_ring(lon, lat, outer)
        for hole in holes:
            hit &= ~points_in_ring(lon, lat, hole)
        inside |= hit
    return inside


def assign_wards(
    lon: Sequence[float] | npt.NDArray[np.float64],
    lat: Sequence[float] | npt.NDArray[np.float64],
    wards: Sequence[Ward],
) -> npt.NDArray[np.int64]:
    """Ward number of each point, -1 outside every ward (BMTC runs well past BBMP's edge).

    Ward boundaries share edges, so a point exactly on one could match two wards; the first
    match wins, which keeps every stop counted once.
    """
    x = np.asarray(lon, dtype=float)
    y = np.asarray(lat, dtype=float)
    out = np.full(x.shape, -1, dtype=np.int64)
    for ward in wards:
        min_lon, min_lat, max_lon, max_lat = ward.bbox
        candidates = np.flatnonzero(
            (out == -1) & (x >= min_lon) & (x <= max_lon) & (y >= min_lat) & (y <= max_lat)
        )
        if candidates.size == 0:
            continue
        hit = points_in_ward(x[candidates], y[candidates], ward)
        out[candidates[hit]] = ward.ward_no
    return out


def walk_access_share(
    ward: Ward,
    stop_lon: npt.NDArray[np.float64],
    stop_lat: npt.NDArray[np.float64],
    radius_m: float = 400.0,
    spacing_m: float = 100.0,
) -> float:
    """Share of the ward's area within `radius_m` (straight line) of any bus stop.

    400 m is the usual "five-minute walk" catchment for a bus stop. The ward is sampled on a
    `spacing_m` grid; each sample counts if a stop lies within the radius. Straight-line
    distance overstates access where roads wind, so this is an upper bound.
    """
    min_lon, min_lat, max_lon, max_lat = ward.bbox
    lat0 = math.radians((min_lat + max_lat) / 2)
    kx, ky = 111_320.0 * math.cos(lat0), 110_540.0
    gx = np.arange(min_lon, max_lon, spacing_m / kx)
    gy = np.arange(min_lat, max_lat, spacing_m / ky)
    px, py = (a.ravel() for a in np.meshgrid(gx, gy))
    inside = points_in_ward(px, py, ward)
    if not inside.any():
        return 0.0
    px, py = px[inside] * kx, py[inside] * ky
    pad_lon, pad_lat = radius_m / kx, radius_m / ky
    near = (
        (stop_lon >= min_lon - pad_lon)
        & (stop_lon <= max_lon + pad_lon)
        & (stop_lat >= min_lat - pad_lat)
        & (stop_lat <= max_lat + pad_lat)
    )
    sx, sy = stop_lon[near] * kx, stop_lat[near] * ky
    if sx.size == 0:
        return 0.0
    covered = np.zeros(px.shape, dtype=bool)
    r2 = radius_m**2
    for start in range(0, sx.size, 512):
        dx = px[:, None] - sx[None, start : start + 512]
        dy = py[:, None] - sy[None, start : start + 512]
        covered |= ((dx * dx + dy * dy) <= r2).any(axis=1)
    return float(covered.mean())
