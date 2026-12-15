"""Namma Metro GTFS: stations, lines and how well buses reach each station.

Pure pandas/numpy on purpose: the metro feed is small (about 90 stations, 4 lines, 100 k stop
times), so it is parsed in the driver, and Spark is only used where the bus side is big.

The feed (Vonter/bmrcl-gtfs, ODbL) is unofficial: built from BMRCL's published timetables,
with intermediate stop times interpolated. Station positions, entrances and line shapes come
from OpenStreetMap.
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from collections.abc import Iterable

import numpy as np
import numpy.typing as npt
import pandas as pd

from common.gtfs_time import format_gtfs_time, parse_gtfs_time

DEFAULT_METRO_URL = "https://raw.githubusercontent.com/Vonter/bmrcl-gtfs/main/gtfs/bmrcl.zip"

REQUIRED_FILES = ("routes", "stops", "trips", "stop_times", "calendar", "shapes")
OPTIONAL_FILES = ("agency", "feed_info", "translations", "transfers")

# "Weekday" means Wednesday service everywhere in this project (gold.stop_service_frequency).
WEEKDAY_COLUMN = "wednesday"
# Morning peak used for the bus vs metro comparison: departures from 08:00 to 09:59.
PEAK_HOURS = (8, 9)
# Five-minute walk, the same catchment as ward walk access (ADR 0011).
INTERCHANGE_RADIUS_M = 400.0
EARTH_RADIUS_M = 6_371_008.8

Feed = dict[str, pd.DataFrame]


def read_feed(zip_bytes: bytes) -> Feed:
    """Every known file of the zip as an all-string DataFrame (blank cells stay "")."""
    feed: Feed = {}
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        names = {n.rsplit("/", 1)[-1]: n for n in z.namelist() if n.endswith(".txt")}
        for name in REQUIRED_FILES + OPTIONAL_FILES:
            member = names.get(f"{name}.txt")
            if member is None:
                if name in REQUIRED_FILES:
                    raise ValueError(f"metro GTFS is missing {name}.txt")
                continue
            with z.open(member) as f:
                df = pd.read_csv(f, dtype=str, keep_default_na=False, encoding="utf-8-sig")
            feed[name] = df.apply(lambda c: c.str.strip())
    return feed


def feed_version(feed: Feed, zip_bytes: bytes) -> str:
    """feed_info.feed_version when present, else a content hash (stable across re-downloads)."""
    info = feed.get("feed_info")
    if info is not None and "feed_version" in info and len(info) and info["feed_version"].iloc[0]:
        return str(info["feed_version"].iloc[0])
    return "sha256-" + hashlib.sha256(zip_bytes).hexdigest()[:12]


def haversine_matrix(
    lat1: npt.ArrayLike, lon1: npt.ArrayLike, lat2: npt.ArrayLike, lon2: npt.ArrayLike
) -> npt.NDArray[np.float64]:
    """Metres between every point of set 1 (rows) and set 2 (columns)."""
    p1 = np.radians(np.asarray(lat1, dtype=float))[:, None]
    p2 = np.radians(np.asarray(lat2, dtype=float))[None, :]
    dl = (
        np.radians(np.asarray(lon2, dtype=float))[None, :]
        - np.radians(np.asarray(lon1, dtype=float))[:, None]
    )
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    out: npt.NDArray[np.float64] = 2 * EARTH_RADIUS_M * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))
    return out


def path_length_m(coords: list[list[float]]) -> float:
    if len(coords) < 2:
        return 0.0
    a = np.asarray(coords, dtype=float)
    lat1, lon1, lat2, lon2 = (np.radians(x) for x in (a[:-1, 1], a[:-1, 0], a[1:, 1], a[1:, 0]))
    h = (
        np.sin((lat2 - lat1) / 2) ** 2
        + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    )
    return float(np.sum(2 * EARTH_RADIUS_M * np.arcsin(np.sqrt(h))))


def _location_type(stops: pd.DataFrame) -> pd.Series:
    return (
        stops["location_type"].replace("", "0")
        if "location_type" in stops
        else pd.Series("0", index=stops.index)
    )


def _weekday_trips(feed: Feed) -> pd.DataFrame:
    cal = feed["calendar"]
    services = set(cal.loc[cal[WEEKDAY_COLUMN] == "1", "service_id"])
    trips = feed["trips"]
    return trips[trips["service_id"].isin(services)]


def _station_of(stops: pd.DataFrame) -> dict[str, str]:
    """Stop id -> station id: platforms map to their parent, stations and lone stops to
    themselves."""
    parent = stops["parent_station"] if "parent_station" in stops else pd.Series("", stops.index)
    lt = _location_type(stops)
    out = {}
    for stop_id, p, t in zip(stops["stop_id"], parent, lt, strict=True):
        out[stop_id] = p if (t == "0" and p) else stop_id
    return out


def _departures(feed: Feed) -> pd.DataFrame:
    """Weekday departures (stop times except each trip's last stop) with station and hour."""
    trips = _weekday_trips(feed)[["trip_id", "route_id"]]
    st = feed["stop_times"][["trip_id", "stop_id", "stop_sequence", "departure_time"]].merge(
        trips, on="trip_id"
    )
    seq = st["stop_sequence"].astype(int)
    last = seq.groupby(st["trip_id"]).transform("max")
    st = st[seq < last].copy()
    st["station_id"] = st["stop_id"].map(_station_of(feed["stops"]))
    st["dep_s"] = [parse_gtfs_time(t) for t in st["departure_time"]]
    st = st.dropna(subset=["dep_s"])
    st["hour"] = (st["dep_s"].astype(int) // 3600) % 24
    return st


def _kannada_names(feed: Feed) -> dict[str, str]:
    tr = feed.get("translations")
    if tr is None or "record_id" not in tr:
        return {}
    kn = tr[(tr["table_name"] == "stops") & (tr["field_name"] == "stop_name")]
    kn = kn[kn["language"] == "kn"]
    return dict(zip(kn["record_id"], kn["translation"], strict=True))


def stations(feed: Feed) -> pd.DataFrame:
    """One row per station that trains call at: names (EN + KN), position, lines, weekday
    trains, first and last train, and entrances ([[lon, lat], ...], the station point when
    OpenStreetMap has none)."""
    stops = feed["stops"]
    lt = _location_type(stops)
    station_of = _station_of(stops)
    called = feed["stop_times"][["trip_id", "stop_id"]].merge(
        feed["trips"][["trip_id", "route_id"]], on="trip_id"
    )
    called["station_id"] = called["stop_id"].map(station_of)
    lines = called.groupby("station_id")["route_id"].agg(lambda s: sorted(set(s)))

    deps = _departures(feed)
    per = deps.groupby("station_id").agg(
        weekday_trains=("trip_id", "size"),
        first_s=("dep_s", "min"),
        last_s=("dep_s", "max"),
    )
    peak = deps[deps["hour"].isin(PEAK_HOURS)].groupby("station_id").size()

    parent = stops["parent_station"] if "parent_station" in stops else pd.Series("", stops.index)
    entrances: dict[str, list[list[float]]] = {}
    for p, la, lo in zip(
        parent[lt == "2"],
        stops.loc[lt == "2", "stop_lat"],
        stops.loc[lt == "2", "stop_lon"],
        strict=True,
    ):
        entrances.setdefault(p, []).append([round(float(lo), 6), round(float(la), 6)])

    kn = _kannada_names(feed)
    rows = []
    # A station is a location_type 1 row, or a stop with no parent that trains call at.
    candidates = stops[(lt == "1") | ((lt == "0") & (parent == ""))]
    for _, s in candidates.iterrows():
        sid = s["stop_id"]
        if sid not in lines.index:
            continue
        lat, lon = float(s["stop_lat"]), float(s["stop_lon"])
        weekday = int(per["weekday_trains"].get(sid, 0))
        rows.append(
            {
                "station_id": sid,
                "station_name": s["stop_name"],
                "station_name_kn": kn.get(sid),
                "lat": lat,
                "lon": lon,
                "lines": lines[sid],
                "is_interchange": len(lines[sid]) > 1,
                "weekday_trains": weekday,
                "peak_trains_per_hour": round(int(peak.get(sid, 0)) / len(PEAK_HOURS), 1),
                "first_train": format_gtfs_time(int(per["first_s"][sid]) % 86400)[:5]
                if weekday
                else None,
                "last_train": format_gtfs_time(int(per["last_s"][sid]) % 86400)[:5]
                if weekday
                else None,
                "entrances": entrances.get(sid) or [[round(lon, 6), round(lat, 6)]],
            }
        )
    return pd.DataFrame(rows)


def lines(feed: Feed) -> pd.DataFrame:
    """One row per line: names, colours, weekday trips, stations, and the longest weekday
    shape as its geometry (short-loop trains run on part of it)."""
    shapes = feed["shapes"].copy()
    shapes["seq"] = shapes["shape_pt_sequence"].astype(int)
    shapes = shapes.sort_values(["shape_id", "seq"])
    coords = {
        sid: [
            [round(float(lo), 6), round(float(la), 6)]
            for la, lo in zip(g["shape_pt_lat"], g["shape_pt_lon"], strict=True)
        ]
        for sid, g in shapes.groupby("shape_id")
    }
    weekday = _weekday_trips(feed)
    station_of = _station_of(feed["stops"])
    called = feed["stop_times"][["trip_id", "stop_id"]].merge(
        feed["trips"][["trip_id", "route_id"]], on="trip_id"
    )
    called["station_id"] = called["stop_id"].map(station_of)
    n_stations = called.groupby("route_id")["station_id"].nunique()

    rows = []
    for _, r in feed["routes"].iterrows():
        rid = r["route_id"]
        trips = weekday[weekday["route_id"] == rid]
        pool = trips if len(trips) else feed["trips"][feed["trips"]["route_id"] == rid]
        shape_ids = [s for s in pool.get("shape_id", pd.Series(dtype=str)).unique() if s in coords]
        best = max(shape_ids, key=lambda s: path_length_m(coords[s]), default=None)
        geom = coords[best] if best else []
        color = (r.get("route_color") or "").lstrip("#")
        rows.append(
            {
                "route_id": rid,
                "line_name": r.get("route_short_name") or rid,
                "route_long_name": r.get("route_long_name") or None,
                "color": f"#{color.upper()}" if len(color) == 6 else None,
                "weekday_trips": len(trips),
                "stations": int(n_stations.get(rid, 0)),
                "length_km": round(path_length_m(geom) / 1000, 2),
                "coords": geom,
            }
        )
    return pd.DataFrame(rows)


def _base_route_name(short_name: str) -> str:
    """'MF-10 D24G-KDG' -> 'MF-10': BMTC lists depot variants as separate routes."""
    return short_name.split()[0] if short_name else short_name


def station_access(
    station_df: pd.DataFrame,
    bus_stops: pd.DataFrame,
    stop_routes: pd.DataFrame,
    radius_m: float = INTERCHANGE_RADIUS_M,
) -> pd.DataFrame:
    """Bus access for each station, measured from its nearest entrance.

    bus_stops: stop_id, stop_name, lat, lon, weekday_departures, peak_departures (served
    stops only). stop_routes: stop_id, route_id, route_short_name.
    """
    lat = bus_stops["lat"].to_numpy(dtype=float)
    lon = bus_stops["lon"].to_numpy(dtype=float)
    routes_at = stop_routes.groupby("stop_id")
    feeder_ids = set(
        stop_routes.loc[stop_routes["route_short_name"].str.startswith("MF"), "route_id"]
    )
    names = dict(zip(stop_routes["route_id"], stop_routes["route_short_name"], strict=False))

    rows = []
    for _, st in station_df.iterrows():
        pts = np.asarray(st["entrances"], dtype=float)
        if lat.size:
            d = haversine_matrix(pts[:, 1], pts[:, 0], lat, lon).min(axis=0)
        else:
            d = np.empty(0)
        near = np.flatnonzero(d <= radius_m)
        near_ids = bus_stops["stop_id"].to_numpy()[near]
        route_ids: set[str] = set()
        for sid in near_ids:
            if sid in routes_at.groups:
                route_ids.update(routes_at.get_group(sid)["route_id"])
        # Count routes by their public number: depot variants ("MF-10 D24G-KDG") are
        # separate route_ids in the feed but one route to a rider.
        public = {_base_route_name(names[r]) or r for r in route_ids}
        feeders = sorted(
            {_base_route_name(names[r]) for r in route_ids & feeder_ids},
            key=_natural_key,
        )
        nearest = int(np.argmin(d)) if d.size else None
        rows.append(
            {
                "station_id": st["station_id"],
                "nearest_bus_stop_m": round(float(d[nearest]), 1) if nearest is not None else None,
                "nearest_bus_stop": bus_stops["stop_name"].iloc[nearest]
                if nearest is not None
                else None,
                "bus_stops_400m": int(near.size),
                "bus_routes_400m": len(public),
                "feeder_routes_400m": len(feeders),
                "feeder_routes": ", ".join(feeders) or None,
                "bus_departures_400m": int(bus_stops["weekday_departures"].iloc[near].sum()),
                "peak_bus_departures_per_hour": round(
                    float(bus_stops["peak_departures"].iloc[near].sum()) / len(PEAK_HOURS), 1
                ),
            }
        )
    out = station_df.drop(columns=["entrances"]).merge(pd.DataFrame(rows), on="station_id")
    # 1 = weakest bus link: fewest buses an hour at the morning peak within the radius,
    # then the farthest nearest stop. Frequency, not route count, is what a rider waits on.
    order = out.sort_values(
        ["peak_bus_departures_per_hour", "nearest_bus_stop_m"],
        ascending=[True, False],
        kind="stable",
    )
    out["access_rank"] = 0
    out.loc[order.index, "access_rank"] = np.arange(1, len(out) + 1)
    return out


def _natural_key(name: str) -> tuple[str, int, str]:
    """MF-2 before MF-10."""
    prefix, _, rest = name.partition("-")
    digits = "".join(ch for ch in rest if ch.isdigit())
    return (prefix, int(digits) if digits else 1_000_000, rest)


def stations_within(
    station_df: pd.DataFrame, lat: Iterable[float], lon: Iterable[float], radius_m: float
) -> npt.NDArray[np.bool_]:
    """Which points lie within radius_m of any station entrance (prefilter for Spark joins)."""
    la = np.asarray(list(lat), dtype=float)
    lo = np.asarray(list(lon), dtype=float)
    if la.size == 0 or station_df.empty:
        return np.zeros(la.shape, dtype=bool)
    pts = np.vstack([np.asarray(e, dtype=float) for e in station_df["entrances"]])
    return bool_any_within(pts, la, lo, radius_m)


def bool_any_within(
    pts: npt.NDArray[np.float64],
    lat: npt.NDArray[np.float64],
    lon: npt.NDArray[np.float64],
    radius_m: float,
) -> npt.NDArray[np.bool_]:
    hit = np.zeros(lat.shape, dtype=bool)
    for start in range(0, pts.shape[0], 64):
        chunk = pts[start : start + 64]
        hit |= (haversine_matrix(chunk[:, 1], chunk[:, 0], lat, lon) <= radius_m).any(axis=0)
    return hit
