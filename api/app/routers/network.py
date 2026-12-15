"""Routes, stops and network KPIs (static GTFS plus the live summary)."""

from __future__ import annotations

import re
import statistics
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, HTTPException, Query

from app.deps import State, live_filter
from app.models import (
    BusyStop,
    ClassCount,
    HeadwayHour,
    LengthBucket,
    LineStringGeometry,
    MetroNetwork,
    NearbyStop,
    NetworkStats,
    NetworkSummary,
    RouteDetail,
    RouteDirection,
    RouteHeadways,
    RouteInfo,
    RouteStop,
    RouteSummary,
    ShapeFeature,
    StopDelay,
    StopFrequency,
    WardCoverage,
)

router = APIRouter(tags=["network"])

ON_TIME_EARLY_S = -60
ON_TIME_LATE_S = 300

ROUTE_SUMMARY_COLS = (
    "route_id, route_short_name, route_long_name, service_class, stops_count, length_km, "
    "trips_per_weekday"
)


@router.get("/routes", response_model=list[RouteSummary])
async def list_routes(
    state: State,
    search: Annotated[str | None, Query(max_length=64, description="Number or place")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> list[dict[str, Any]]:
    """Route search. Exact and prefix matches on the route number rank first, then busiest."""
    if not search:
        return await state.db.fetch_all(
            f"SELECT {ROUTE_SUMMARY_COLS} FROM serving.routes "  # noqa: S608 - constant columns
            "ORDER BY trips_per_weekday DESC NULLS LAST, route_short_name LIMIT %s",
            (limit,),
        )
    term = search.strip()
    key = _route_key(term)
    return await state.db.fetch_all(
        f"""
        SELECT {ROUTE_SUMMARY_COLS} FROM serving.routes
        WHERE (%(key)s <> '' AND {ROUTE_KEY_SQL} LIKE %(key_like)s)
           OR route_long_name ILIKE %(like)s
        ORDER BY ({ROUTE_KEY_SQL} = %(key)s) DESC,
                 ({ROUTE_KEY_SQL} LIKE %(key_prefix)s) DESC,
                 trips_per_weekday DESC NULLS LAST, route_short_name
        LIMIT %(limit)s
        """,  # noqa: S608 - constant SQL fragments only
        {
            "key": key,
            "key_like": f"%{key}%",
            "key_prefix": f"{key}%",
            "like": f"%{_escape_like(term)}%",
            "limit": limit,
        },
    )


# Route numbers are written many ways ("500-D", "500D", "500 d"): compare them with
# punctuation and spaces removed, so typing "500d" finds 500-D first.
ROUTE_KEY_SQL = "regexp_replace(lower(route_short_name), '[^a-z0-9]', '', 'g')"


def _route_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/routes/{route_id}", response_model=RouteDetail)
async def route_detail(state: State, route_id: str) -> RouteDetail:
    """Route, plus per direction: the main shape as GeoJSON and its ordered stops."""
    route = await state.db.fetch_one(
        "SELECT * FROM serving.routes WHERE route_id = %s", (route_id,)
    )
    if route is None:
        raise HTTPException(404, f"route {route_id!r} not found")
    variants = await state.db.fetch_all(
        "SELECT v.direction_id, v.shape_id, v.trip_headsign, s.length_m, s.coords "
        "FROM serving.route_variants v LEFT JOIN serving.shapes s USING (shape_id) "
        "WHERE v.route_id = %s ORDER BY v.direction_id",
        (route_id,),
    )
    stops = await state.db.fetch_all(
        "SELECT rs.direction_id, rs.stop_sequence, rs.stop_id, s.stop_name, s.stop_name_kn, "
        "s.lat, s.lon, rs.dist_m "
        "FROM serving.route_stops rs JOIN serving.stops s USING (stop_id) "
        "WHERE rs.route_id = %s ORDER BY rs.direction_id, rs.stop_sequence",
        (route_id,),
    )
    directions = []
    for v in variants:
        shape = None
        if v["coords"] is not None:
            shape = ShapeFeature(
                geometry=LineStringGeometry(coordinates=v["coords"]),
                properties={
                    "route_id": route_id,
                    "direction_id": v["direction_id"],
                    "shape_id": v["shape_id"],
                    "length_m": v["length_m"],
                },
            )
        directions.append(
            RouteDirection(
                direction_id=v["direction_id"],
                headsign=v["trip_headsign"],
                shape=shape,
                stops=[
                    RouteStop(**{k: s[k] for k in RouteStop.model_fields})
                    for s in stops
                    if s["direction_id"] == v["direction_id"]
                ],
            )
        )
    return RouteDetail(route=RouteInfo(**route), directions=directions)


@router.get("/routes/{route_id}/headways", response_model=RouteHeadways)
async def route_headways(state: State, route_id: str) -> RouteHeadways:
    """Headway regularity by hour and stop-by-stop delay, from the gold performance marts."""
    exists = await state.db.fetch_one(
        "SELECT 1 AS x FROM serving.routes WHERE route_id = %s", (route_id,)
    )
    if exists is None:
        raise HTTPException(404, f"route {route_id!r} not found")
    hours = await state.db.fetch_all(
        "SELECT direction_id, hour, headways, mean_headway_s, headway_cov, bunching_rate "
        "FROM serving.headway_regularity WHERE route_id = %s ORDER BY direction_id, hour",
        (route_id,),
    )
    delays = await state.db.fetch_all(
        "SELECT d.direction_id, d.stop_sequence, s.stop_name, d.avg_delay_s, d.p90_delay_s, "
        "d.observations FROM serving.route_stop_delay d "
        "LEFT JOIN serving.route_stops rs USING (route_id, direction_id, stop_sequence) "
        "LEFT JOIN serving.stops s ON s.stop_id = rs.stop_id "
        "WHERE d.route_id = %s ORDER BY d.direction_id, d.stop_sequence",
        (route_id,),
    )
    return RouteHeadways(
        route_id=route_id,
        hours=[HeadwayHour(**h) for h in hours],
        stop_delays=[StopDelay(**d) for d in delays],
    )


@router.get("/stops/near", response_model=list[NearbyStop])
async def stops_near(
    state: State,
    lat: Annotated[float, Query(ge=-90, le=90)],
    lon: Annotated[float, Query(ge=-180, le=180)],
    radius: Annotated[int, Query(ge=10, le=5000, description="metres")] = 500,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[dict[str, Any]]:
    """Stops within `radius` metres, nearest first (bounding-box prefilter on the index)."""
    return await state.db.fetch_all(
        """
        WITH box AS (
            SELECT %(lat)s::float8 AS lat, %(lon)s::float8 AS lon,
                   %(r)s / 110540.0 AS dlat,
                   %(r)s / (111320.0 * cos(radians(%(lat)s))) AS dlon
        ), cand AS (
            SELECT s.*, 2 * 6371000 * asin(sqrt(
                       power(sin(radians(s.lat - box.lat) / 2), 2)
                     + cos(radians(box.lat)) * cos(radians(s.lat))
                       * power(sin(radians(s.lon - box.lon) / 2), 2))) AS distance_m
            FROM serving.stops s, box
            WHERE s.lat BETWEEN box.lat - box.dlat AND box.lat + box.dlat
              AND s.lon BETWEEN box.lon - box.dlon AND box.lon + box.dlon
        )
        SELECT stop_id, stop_code, stop_name, stop_name_kn, lat, lon,
               round(distance_m::numeric, 1)::float8 AS distance_m,
               weekday_departures, routes_serving
        FROM cand WHERE distance_m <= %(r)s
        ORDER BY distance_m LIMIT %(limit)s
        """,
        {"lat": lat, "lon": lon, "r": float(radius), "limit": limit},
    )


@router.get("/network/summary", response_model=NetworkSummary)
async def network_summary(state: State) -> NetworkSummary:
    """KPI strip: active buses, delay, on-time %, bunching in the last hour."""
    live = await state.db.fetch_one(
        f"""
        SELECT count(*) AS active_buses,
               avg(schedule_deviation_s)::float8 AS avg_delay_s,
               100.0 * avg((schedule_deviation_s BETWEEN {ON_TIME_EARLY_S} AND {ON_TIME_LATE_S})
                           ::int)::float8 AS on_time_pct,
               count(DISTINCT route_id) AS routes_active,
               max(event_ts) AS sim_time
        FROM serving.live_vehicles WHERE {live_filter(state.settings)}
        """  # noqa: S608 - only integer constants are interpolated
    )
    alerts = await state.db.fetch_all(
        "SELECT alert_type, count(*) AS n FROM serving.live_alerts "
        "WHERE created_at > now() - interval '1 hour' GROUP BY alert_type"
    )
    totals = await state.db.fetch_one(
        "SELECT (SELECT count(*) FROM serving.routes) AS routes, "
        "(SELECT count(*) FROM serving.stops) AS stops"
    )
    by_type = {"bunching": 0, "stall": 0, "congestion": 0} | {
        a["alert_type"]: a["n"] for a in alerts
    }
    assert live is not None and totals is not None
    return NetworkSummary(
        active_buses=live["active_buses"],
        avg_delay_s=_round(live["avg_delay_s"], 1),
        on_time_pct=_round(live["on_time_pct"], 1),
        bunching_events_last_hour=by_type["bunching"],
        alerts_last_hour=by_type,
        routes_active=live["routes_active"],
        sim_time=live["sim_time"],
        network={"routes": totals["routes"], "stops": totals["stops"]},
    )


LENGTH_BUCKET_KM = 5
LENGTH_BUCKETS = 12  # 0-5, 5-10, ... 55-60, then 60+


@router.get("/network/stats", response_model=NetworkStats)
async def network_stats(state: State) -> NetworkStats:
    """Static network profile for the Network page (from the exported GTFS marts)."""
    totals = await state.db.fetch_one(
        "SELECT (SELECT count(*) FROM serving.routes)::int AS routes, "
        "(SELECT count(*) FROM serving.stops)::int AS stops, "
        "(SELECT coalesce(sum(trips_per_weekday), 0) FROM serving.routes)::int AS trips, "
        "(SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY length_km) "
        " FROM serving.routes)::float8 AS median_km"
    )
    hist = await state.db.fetch_all(
        "SELECT least(floor(length_km / %(w)s)::int, %(n)s) AS b, count(*)::int AS routes "
        "FROM serving.routes WHERE length_km IS NOT NULL GROUP BY 1 ORDER BY 1",
        {"w": LENGTH_BUCKET_KM, "n": LENGTH_BUCKETS},
    )
    classes = await state.db.fetch_all(
        "SELECT coalesce(service_class, 'Unknown') AS service_class, count(*)::int AS routes, "
        "coalesce(sum(trips_per_weekday), 0)::int AS trips_per_weekday "
        "FROM serving.routes GROUP BY 1 ORDER BY routes DESC"
    )
    busiest = await state.db.fetch_all(
        "SELECT stop_id, stop_name, stop_name_kn, lat, lon, weekday_departures, routes_serving "
        "FROM serving.stops ORDER BY weekday_departures DESC, stop_id LIMIT 15"
    )
    assert totals is not None
    counts = {h["b"]: h["routes"] for h in hist}
    buckets = [
        LengthBucket(
            min_km=b * LENGTH_BUCKET_KM,
            max_km=None if b == LENGTH_BUCKETS else (b + 1) * LENGTH_BUCKET_KM,
            routes=counts.get(b, 0),
        )
        for b in range(LENGTH_BUCKETS + 1)
    ]
    return NetworkStats(
        routes=totals["routes"],
        stops=totals["stops"],
        trips_per_weekday=totals["trips"],
        median_route_km=_round(totals["median_km"], 1),
        length_histogram=buckets,
        service_classes=[ClassCount(**c) for c in classes],
        busiest_stops=[BusyStop(**b) for b in busiest],
    )


@router.get("/stops/frequency", response_model=StopFrequency)
async def stops_frequency(state: State) -> StopFrequency:
    """Every stop with its weekday departures, for the service-frequency map (~10k rows)."""
    rows = await state.db.fetch_all(
        "SELECT lon, lat, weekday_departures FROM serving.stops ORDER BY weekday_departures"
    )
    return StopFrequency(
        stops=[(round(r["lon"], 5), round(r["lat"], 5), r["weekday_departures"]) for r in rows]
    )


WARD_SOURCE = (
    "BBMP ward map (2010, 198 wards) with Census 2011 population, from DataMeet "
    "Municipal_Spatial_Data (CC BY-SA 2.5 India)"
)


@router.get("/network/wards", response_model=WardCoverage)
async def ward_coverage(state: State) -> dict[str, Any]:
    """Every BBMP ward with bus stop coverage per resident, as GeoJSON (~190 KB)."""
    try:
        rows = await state.db.fetch_all("SELECT * FROM serving.ward_coverage ORDER BY ward_no")
    except psycopg.errors.UndefinedTable:  # database created before 05_wards.sql
        rows = []
    if not rows:
        raise HTTPException(404, "no ward coverage yet: run `make wards` then `make export`")
    population = sum(r["population"] for r in rows)
    per_10k = sorted(r["stops_per_10k"] for r in rows)
    mid = len(per_10k) // 2
    median = per_10k[mid] if len(per_10k) % 2 else (per_10k[mid - 1] + per_10k[mid]) / 2
    low_access = sum(r["population"] for r in rows if r["walk_access_pct"] < 50)
    return {
        "features": [
            {
                "geometry": r["geometry"],
                "properties": {k: v for k, v in r.items() if k != "geometry"},
            }
            for r in rows
        ],
        "population": population,
        "stops_in_wards": sum(r["stops"] for r in rows),
        "median_stops_per_10k": round(median, 2),
        "population_low_walk_access_pct": round(100 * low_access / population, 1)
        if population
        else None,
        "source": WARD_SOURCE,
    }


METRO_SOURCE = (
    "Unofficial Namma Metro GTFS by Vonter/bmrcl-gtfs (ODbL), from BMRCL's published "
    "timetables and OpenStreetMap"
)


@router.get("/network/metro", response_model=MetroNetwork)
async def metro_network(state: State) -> dict[str, Any]:
    """Namma Metro lines and stations, with how well buses serve each station."""
    try:
        lines = await state.db.fetch_all(
            "SELECT * FROM serving.metro_lines ORDER BY length_km DESC"
        )
        stations = await state.db.fetch_all(
            "SELECT * FROM serving.metro_stations ORDER BY access_rank"
        )
    except psycopg.errors.UndefinedTable:  # database created before 06_metro.sql
        lines, stations = [], []
    if not stations:
        raise HTTPException(404, "no metro data yet: run `make metro` then `make export`")
    nearest = [s["nearest_bus_stop_m"] for s in stations if s["nearest_bus_stop_m"] is not None]
    return {
        "lines": lines,
        "stations": stations,
        "median_nearest_bus_stop_m": _round(statistics.median(nearest), 1) if nearest else None,
        "median_peak_buses_per_hour": _round(
            statistics.median(s["peak_bus_departures_per_hour"] for s in stations), 1
        ),
        "stations_with_feeder": sum(1 for s in stations if s["feeder_routes_400m"] > 0),
        "source": METRO_SOURCE,
    }


def _round(v: float | None, nd: int) -> float | None:
    return None if v is None else round(v, nd)
