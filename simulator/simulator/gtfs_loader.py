"""Load the static GTFS network the simulator drives buses on.

Why: the simulator must move buses along the *real* BMTC network on the *real* timetable, so
bunching and delays look like Bengaluru rather than random noise. It reads the extracted GTFS
files (the same ones bronze ingests) once at start-up into compact numpy arrays: per shape the
cumulative distance and coordinates, per trip the stop distances and scheduled times. That keeps
per-tick work to a couple of `np.interp` calls per bus, so 300+ buses tick in milliseconds.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import numpy.typing as npt
import pandas as pd

log = logging.getLogger(__name__)

FloatArray = npt.NDArray[np.float64]
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def parse_gtfs_time(value: str | None) -> int | None:
    """``HH:MM:SS`` (HH may be >= 24) to seconds since service-day start; None if malformed.

    Same rule as ``spark/common/gtfs_time.py``; duplicated so the simulator image does not
    need PySpark.
    """
    if value is None:
        return None
    parts = str(value).strip().split(":")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    h, m, s = (int(p) for p in parts)
    if m >= 60 or s >= 60:
        return None
    return h * 3600 + m * 60 + s


@dataclass(frozen=True)
class Shape:
    """A route geometry as parallel arrays, ordered by cumulative distance (metres)."""

    shape_id: str
    dist_m: FloatArray
    lat: FloatArray
    lon: FloatArray

    @property
    def length_m(self) -> float:
        return float(self.dist_m[-1])


@dataclass(frozen=True)
class Trip:
    """One scheduled bus run: where each stop is along the shape and when the bus is due."""

    trip_id: str
    route_id: str
    route_short_name: str
    direction_id: int
    shape_id: str
    stop_ids: tuple[str, ...]
    stop_sequences: npt.NDArray[np.int64]
    stop_dist_m: FloatArray
    arrival_s: FloatArray
    departure_s: FloatArray

    @property
    def start_s(self) -> float:
        return float(self.departure_s[0])

    @property
    def end_s(self) -> float:
        return float(self.arrival_s[-1])


@dataclass
class Network:
    """Everything the simulator needs, indexed for fast lookup."""

    trips: dict[str, Trip]
    shapes: dict[str, Shape]
    service_days: dict[str, frozenset[int]] = field(default_factory=dict)
    trip_service: dict[str, str] = field(default_factory=dict)

    def runs_on(self, trip_id: str, weekday: int) -> bool:
        """True if the trip's service runs on `weekday` (0 = Monday)."""
        service = self.trip_service.get(trip_id)
        days = self.service_days.get(service or "")
        return days is None or weekday in days


def _read(path: Path, usecols: Iterable[str]) -> pd.DataFrame:
    # pyarrow parses the 170 MB shapes.txt several times faster than the C engine.
    return pd.read_csv(
        path, usecols=list(usecols), dtype=str, keep_default_na=False, engine="pyarrow"
    )


def _monotonic(dist: FloatArray) -> FloatArray:
    """Make cumulative distances non-decreasing (np.interp needs sorted x)."""
    return np.maximum.accumulate(dist)


def build_shapes(df: pd.DataFrame) -> dict[str, Shape]:
    """Group shape points into `Shape` objects (vectorised, like `build_trips`)."""
    pts = pd.DataFrame(
        {
            "shape_id": df["shape_id"].to_numpy(),
            "seq": df["shape_pt_sequence"].astype(np.int64).to_numpy(),
            "lat": df["shape_pt_lat"].astype(float).to_numpy(),
            "lon": df["shape_pt_lon"].astype(float).to_numpy(),
            "dist": pd.to_numeric(df["shape_dist_traveled"], errors="coerce").to_numpy(),
        }
    ).sort_values(["shape_id", "seq"], kind="stable")
    ids = pts["shape_id"].to_numpy()
    if len(ids) == 0:
        return {}
    bounds = np.flatnonzero(ids[1:] != ids[:-1]) + 1
    lat_all, lon_all, dist_all = (pts[c].to_numpy(dtype=float) for c in ("lat", "lon", "dist"))
    shapes: dict[str, Shape] = {}
    for a, b in zip(
        np.concatenate([[0], bounds]), np.concatenate([bounds, [len(ids)]]), strict=True
    ):
        lat, lon, dist = lat_all[a:b], lon_all[a:b], dist_all[a:b]
        if np.isnan(dist).any():
            dist = cumulative_distance_m(lat, lon)
        sid = str(ids[a])
        shapes[sid] = Shape(sid, _monotonic(dist), lat, lon)
    return shapes


def cumulative_distance_m(lat: FloatArray, lon: FloatArray) -> FloatArray:
    """Cumulative haversine distance along a polyline, starting at 0."""
    r = 6_371_008.8
    p = np.radians(lat)
    dp = np.diff(p)
    dl = np.radians(np.diff(lon))
    a = np.sin(dp / 2) ** 2 + np.cos(p[:-1]) * np.cos(p[1:]) * np.sin(dl / 2) ** 2
    seg = 2 * r * np.arcsin(np.sqrt(a))
    return np.concatenate([[0.0], np.cumsum(seg)])


def gtfs_times_to_seconds(values: pd.Series) -> FloatArray:
    """Vectorised `parse_gtfs_time` for a whole column (NaN where malformed).

    A feed has millions of time cells but only tens of thousands of distinct values, so each
    distinct string is parsed once and the results are broadcast back by code.
    """
    codes, uniques = pd.factorize(values, use_na_sentinel=True)
    parsed = np.array(
        [np.nan if (x := parse_gtfs_time(str(u))) is None else float(x) for u in uniques] + [np.nan]
    )
    return np.asarray(parsed[codes], dtype=float)  # code -1 picks the trailing NaN


def build_trips(
    stop_times: pd.DataFrame, trips: pd.DataFrame, routes: pd.DataFrame
) -> dict[str, Trip]:
    """Turn stop_times rows into `Trip` objects (skips trips with unusable times).

    Fully vectorised: rows are sorted once, then each trip is a slice of shared numpy arrays,
    which loads the 2.1 M-row BMTC feed in seconds instead of a minute.
    """
    arr = gtfs_times_to_seconds(stop_times["arrival_time"])
    dep = gtfs_times_to_seconds(stop_times["departure_time"])
    st = pd.DataFrame(
        {
            "trip_id": stop_times["trip_id"].to_numpy(),
            "stop_id": stop_times["stop_id"].to_numpy(),
            "seq": stop_times["stop_sequence"].astype(np.int64).to_numpy(),
            "arr": np.where(np.isnan(arr), dep, arr),
            "dep": np.where(np.isnan(dep), arr, dep),
            "dist": pd.to_numeric(stop_times["shape_dist_traveled"], errors="coerce").to_numpy(),
        }
    )
    st = st.dropna(subset=["arr", "dep", "dist"]).sort_values(["trip_id", "seq"], kind="stable")

    trip_ids = st["trip_id"].to_numpy()
    if len(trip_ids) == 0:
        return {}
    bounds = np.flatnonzero(trip_ids[1:] != trip_ids[:-1]) + 1
    starts = np.concatenate([[0], bounds])
    ends = np.concatenate([bounds, [len(trip_ids)]])
    stop_ids = st["stop_id"].to_numpy()
    seqs = st["seq"].to_numpy()
    arrs, deps, dists = (st[c].to_numpy(dtype=float) for c in ("arr", "dep", "dist"))

    meta = trips.merge(routes, on="route_id", how="left").drop_duplicates("trip_id")
    info = {
        str(r.trip_id): (
            str(r.route_id),
            str(r.route_short_name or ""),
            int(r.direction_id or 0),
            str(r.shape_id),
        )
        for r in meta.itertuples(index=False)
    }
    out: dict[str, Trip] = {}
    for a, b in zip(starts, ends, strict=True):
        tid = str(trip_ids[a])
        if b - a < 2 or tid not in info:
            continue
        route_id, short_name, direction_id, shape_id = info[tid]
        out[tid] = Trip(
            trip_id=tid,
            route_id=route_id,
            route_short_name=short_name,
            direction_id=direction_id,
            shape_id=shape_id,
            stop_ids=tuple(stop_ids[a:b]),
            stop_sequences=seqs[a:b],
            stop_dist_m=_monotonic(dists[a:b]),
            arrival_s=arrs[a:b],
            departure_s=deps[a:b],
        )
    return out


def build_service_days(calendar: pd.DataFrame) -> dict[str, frozenset[int]]:
    """service_id -> set of weekdays (0 = Monday) it runs on."""
    return {
        str(r["service_id"]): frozenset(i for i, d in enumerate(WEEKDAYS) if r[d] == "1")
        for _, r in calendar.iterrows()
    }


def load_network(gtfs_dir: Path, route_filter: set[str] | None = None) -> Network:
    """Load GTFS from an extracted feed folder.

    `route_filter` matches either `route_id` or `route_short_name` (e.g. {"500-D", "335-E"}),
    which keeps start-up fast when demoing a few corridors.
    """
    routes = _read(gtfs_dir / "routes.txt", ["route_id", "route_short_name"])
    if route_filter:
        routes = routes[
            routes["route_id"].isin(route_filter) | routes["route_short_name"].isin(route_filter)
        ]
        if routes.empty:
            raise ValueError(f"No routes match {sorted(route_filter)}")

    trips = _read(
        gtfs_dir / "trips.txt", ["route_id", "service_id", "trip_id", "direction_id", "shape_id"]
    )
    trips = trips[trips["route_id"].isin(routes["route_id"])]
    stop_times = _read(
        gtfs_dir / "stop_times.txt",
        [
            "trip_id",
            "arrival_time",
            "departure_time",
            "stop_id",
            "stop_sequence",
            "shape_dist_traveled",
        ],
    )
    stop_times = stop_times[stop_times["trip_id"].isin(trips["trip_id"])]
    shapes = _read(
        gtfs_dir / "shapes.txt",
        ["shape_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence", "shape_dist_traveled"],
    )
    shapes = shapes[shapes["shape_id"].isin(trips["shape_id"])]
    calendar = _read(gtfs_dir / "calendar.txt", ["service_id", *WEEKDAYS])

    network = Network(
        trips=build_trips(stop_times, trips, routes),
        shapes=build_shapes(shapes),
        service_days=build_service_days(calendar),
        trip_service=dict(zip(trips["trip_id"], trips["service_id"], strict=True)),
    )
    # Drop trips whose shape is missing (cannot be drawn on the map).
    network.trips = {k: t for k, t in network.trips.items() if t.shape_id in network.shapes}
    log.info("Loaded %d trips on %d shapes", len(network.trips), len(network.shapes))
    return network
