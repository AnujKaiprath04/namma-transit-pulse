"""Copy the static network and gold marts from the lakehouse into Postgres for the API.

Why a serving copy: the API answers map and search requests in milliseconds; reading Delta
files per request would take seconds. Postgres holds small, query-shaped tables (one row per
route, per stop, per simplified shape) refreshed after each batch run.

Each table is replaced inside one transaction (DELETE + COPY), so API readers keep seeing the
previous version until the new one commits: re-running is idempotent and never shows a
half-loaded table.

Usage:
    python -m jobs.export_serving
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Iterable, Sequence
from typing import Any, cast

import numpy as np
import numpy.typing as npt
import pandas as pd
import psycopg
from psycopg.types.json import Jsonb
from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from common.config import Settings, load_settings
from common.delta_io import table_exists
from common.serving import dsn_from_env
from common.spark_session import get_spark

log = logging.getLogger("export_serving")

SIMPLIFY_TOLERANCE_M = 5.0
WARD_SIMPLIFY_M = 20.0  # ward outlines only need to read at city zoom
WARD_COLS = [
    "ward_no",
    "ward_name",
    "assembly_constituency",
    "population",
    "area_sq_km",
    "population_per_sq_km",
    "stops",
    "weekday_departures",
    "routes_serving",
    "stops_per_10k",
    "departures_per_1k",
    "stops_per_sq_km",
    "walk_access_pct",
    "coverage_rank",
    "centroid_lat",
    "centroid_lon",
    "geometry",
]


METRO_SIMPLIFY_M = 10.0
METRO_LINE_COLS = [
    "route_id",
    "line_name",
    "route_long_name",
    "color",
    "weekday_trips",
    "stations",
    "length_km",
    "coords",
]
METRO_STATION_COLS = [
    "station_id",
    "station_name",
    "station_name_kn",
    "lat",
    "lon",
    "lines",
    "is_interchange",
    "weekday_trains",
    "peak_trains_per_hour",
    "first_train",
    "last_train",
    "nearest_bus_stop_m",
    "nearest_bus_stop",
    "bus_stops_400m",
    "bus_routes_400m",
    "feeder_routes_400m",
    "feeder_routes",
    "bus_departures_400m",
    "peak_bus_departures_per_hour",
    "access_rank",
]


# ---------------------------------------------------------------------- geometry
def simplify(lon: npt.NDArray[np.float64], lat: npt.NDArray[np.float64], tol_m: float) -> list[int]:
    """Ramer-Douglas-Peucker on a local metre projection; returns kept indices.

    Shapes average ~500 points; simplifying to 5 m keeps the drawn line identical at street
    zoom while cutting the payload the map downloads several-fold.
    """
    n = len(lon)
    if n <= 2:
        return list(range(n))
    kx = 111_320.0 * np.cos(np.radians(float(np.mean(lat))))
    x, y = lon * kx, lat * 110_540.0
    keep = np.zeros(n, dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        dx, dy = x[b] - x[a], y[b] - y[a]
        seg = np.hypot(dx, dy)
        px, py = x[a + 1 : b] - x[a], y[a + 1 : b] - y[a]
        d = np.abs(dx * py - dy * px) / seg if seg > 0 else np.hypot(px, py)
        i = int(np.argmax(d))
        if d[i] > tol_m:
            k = a + 1 + i
            keep[k] = True
            stack.extend([(a, k), (k, b)])
    return [int(i) for i in np.flatnonzero(keep)]


def simplify_multipolygon(geometry_json: str, tol_m: float = WARD_SIMPLIFY_M) -> str:
    """Simplify every ring of a GeoJSON (Multi)Polygon; rings stay closed and >= 4 points."""
    geom = json.loads(geometry_json)
    polys = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]
    out = []
    for poly in polys:
        rings = []
        for ring in poly:
            arr = np.asarray(ring, dtype=float)
            keep = simplify(arr[:, 0], arr[:, 1], tol_m)
            if len(keep) < 4:
                keep = list(range(len(arr)))
            rings.append([[round(x, 6), round(y, 6)] for x, y in arr[keep, :2]])
        out.append(rings)
    return json.dumps({"type": "MultiPolygon", "coordinates": out}, separators=(",", ":"))


def ward_coverage(coverage: DataFrame, wards: DataFrame) -> Iterable[tuple[Any, ...]]:
    """gold.ward_coverage rows with each ward's simplified outline from silver.wards."""
    joined = pd.DataFrame(coverage.join(wards.select("ward_no", "geometry"), "ward_no").toPandas())
    for row in joined.itertuples(index=False):
        values = row._asdict()
        values["geometry"] = simplify_multipolygon(values["geometry"])
        yield tuple(_py(values[c]) for c in WARD_COLS)


def simplify_path(coords_json: str, tol_m: float = METRO_SIMPLIFY_M) -> str:
    """Simplify a [[lon, lat], ...] line, keeping both ends."""
    arr = np.asarray(json.loads(coords_json), dtype=float)
    if len(arr) < 3:
        return json.dumps(arr.round(6).tolist(), separators=(",", ":"))
    keep = simplify(arr[:, 0], arr[:, 1], tol_m)
    return json.dumps([[round(x, 6), round(y, 6)] for x, y in arr[keep, :2]], separators=(",", ":"))


def metro_line_rows(lines: DataFrame) -> list[tuple[Any, ...]]:
    pdf = cast(pd.DataFrame, lines.select(*METRO_LINE_COLS).toPandas())
    pdf["coords"] = [simplify_path(c) for c in pdf["coords"]]
    return list(pdf.itertuples(index=False, name=None))


def metro_station_rows(access: DataFrame) -> list[tuple[Any, ...]]:
    pdf = cast(pd.DataFrame, access.select(*METRO_STATION_COLS).toPandas())
    pdf["lines"] = [list(v) for v in pdf["lines"]]  # numpy array -> list for COPY
    return list(pdf.itertuples(index=False, name=None))


# ---------------------------------------------------------------------- frames
def primary_variants(trips: DataFrame) -> DataFrame:
    """Most-used shape (and its headsign) per route and direction."""
    counts = trips.groupBy("route_id", "direction_id", "shape_id").agg(
        F.count("*").alias("trips"),
        F.first("trip_headsign", ignorenulls=True).alias("trip_headsign"),
    )
    w = Window.partitionBy("route_id", "direction_id").orderBy(F.col("trips").desc(), "shape_id")
    return counts.withColumn("rk", F.row_number().over(w)).where("rk = 1").drop("rk")


ROUTE_STOP_COLS = [
    "route_id",
    "direction_id",
    "stop_sequence",
    "stop_id",
    "dist_m",
    "sched_offset_s",
]


def route_stops(variants: DataFrame, trips: DataFrame, stop_times: DataFrame) -> DataFrame:
    """Ordered stops of one representative trip per primary variant."""
    rep = (
        trips.join(
            variants.select("route_id", "direction_id", "shape_id"),
            ["route_id", "direction_id", "shape_id"],
        )
        .groupBy("route_id", "direction_id")
        .agg(F.min("trip_id").alias("trip_id"))
    )
    first = Window.partitionBy("route_id", "direction_id")
    return rep.join(stop_times, "trip_id").select(
        "route_id",
        "direction_id",
        "stop_sequence",
        "stop_id",
        F.col("shape_dist_m").alias("dist_m"),
        # Timetable seconds from the first stop: the ETA model's per-segment schedule.
        (F.col("arrival_s") - F.min("arrival_s").over(first)).cast("int").alias("sched_offset_s"),
    )


def stops_with_frequency(stops: DataFrame, freq: DataFrame) -> DataFrame:
    weekday = (
        freq.where(F.col("day_type") == "weekday")
        .groupBy("stop_id")
        .agg(
            F.sum("departures").alias("weekday_departures"),
            F.max("routes_serving").alias("routes_serving"),
        )
    )
    return stops.join(weekday, "stop_id", "left").select(
        "stop_id",
        "stop_code",
        "stop_name",
        "stop_name_kn",
        F.col("stop_lat").alias("lat"),
        F.col("stop_lon").alias("lon"),
        F.coalesce("weekday_departures", F.lit(0)).alias("weekday_departures"),
        F.coalesce("routes_serving", F.lit(0)).alias("routes_serving"),
    )


def shape_rows(shapes: pd.DataFrame) -> Iterable[tuple[str, float, str]]:
    """(shape_id, length_m, coords JSON) with simplified geometry."""
    shapes = shapes.sort_values(["shape_id", "shape_pt_sequence"], kind="stable")
    ids = shapes["shape_id"].to_numpy()
    lon = shapes["lon"].to_numpy(float)
    lat = shapes["lat"].to_numpy(float)
    dist = shapes["shape_dist_m"].to_numpy(float)
    bounds = np.flatnonzero(ids[1:] != ids[:-1]) + 1
    for a, b in zip(np.r_[0, bounds], np.r_[bounds, len(ids)], strict=True):
        keep = simplify(lon[a:b], lat[a:b], SIMPLIFY_TOLERANCE_M)
        coords = [[round(float(lon[a + i]), 6), round(float(lat[a + i]), 6)] for i in keep]
        yield str(ids[a]), float(np.nanmax(dist[a:b])), json.dumps(coords, separators=(",", ":"))


# ---------------------------------------------------------------------- loading
def _py(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, (np.generic,)):
        v = v.item()
    if isinstance(v, float) and np.isnan(v):
        return None
    return v


def replace_table(
    conn: psycopg.Connection[Any], table: str, columns: Sequence[str], rows: Iterable[Sequence[Any]]
) -> int:
    """DELETE + COPY in the caller's transaction (readers see old rows until commit)."""
    n = 0
    with conn.cursor() as cur:
        cur.execute(f"DELETE FROM serving.{table}")  # noqa: S608 - table names are constants
        with cur.copy(f"COPY serving.{table} ({', '.join(columns)}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row([_py(v) for v in row])
                n += 1
    log.info("serving.%s <- %d rows", table, n)
    return n


def _rows(df: DataFrame, columns: Sequence[str]) -> list[tuple[Any, ...]]:
    pdf = cast(pd.DataFrame, df.select(*columns).toPandas())
    return list(pdf.itertuples(index=False, name=None))


def run(spark: SparkSession, settings: Settings, dsn: str) -> dict[str, int]:
    """Export everything; gold performance marts are optional (they need live GPS first)."""
    spark.conf.set("spark.sql.execution.arrow.pyspark.enabled", "true")

    def read(layer: str, name: str) -> DataFrame:
        return spark.read.format("delta").load(settings.table_path(layer, name))

    trips = read("silver", "trips")
    variants = primary_variants(trips)
    used_shapes = variants.select("shape_id").distinct()
    shapes_pd = cast(
        pd.DataFrame,
        read("silver", "shapes")
        .join(used_shapes, "shape_id")
        .select("shape_id", "shape_pt_sequence", "lon", "lat", "shape_dist_m")
        .toPandas(),
    )

    route_cols = [
        "route_id",
        "route_short_name",
        "route_long_name",
        "service_class",
        "has_mobile_ticketing",
        "stops_count",
        "length_km",
        "trips_per_weekday",
        "avg_trips_per_day",
        "first_departure",
        "last_departure",
        "avg_scheduled_speed_kmph",
        "avg_trip_duration_min",
    ]
    plan: list[tuple[str, list[str], Iterable[Sequence[Any]]]] = [
        ("routes", route_cols, _rows(read("gold", "route_summary"), route_cols)),
        (
            "route_variants",
            ["route_id", "direction_id", "shape_id", "trip_headsign", "trips"],
            _rows(variants, ["route_id", "direction_id", "shape_id", "trip_headsign", "trips"]),
        ),
        (
            "route_stops",
            ROUTE_STOP_COLS,
            _rows(route_stops(variants, trips, read("silver", "stop_times")), ROUTE_STOP_COLS),
        ),
        ("shapes", ["shape_id", "length_m", "coords"], list(shape_rows(shapes_pd))),
    ]
    stop_cols = [
        "stop_id",
        "stop_code",
        "stop_name",
        "stop_name_kn",
        "lat",
        "lon",
        "weekday_departures",
        "routes_serving",
    ]
    plan.append(
        (
            "stops",
            stop_cols,
            _rows(
                stops_with_frequency(
                    read("silver", "stops"), read("gold", "stop_service_frequency")
                ),
                stop_cols,
            ),
        )
    )

    optional = {
        "corridor_speed_hourly": [
            "h3_cell",
            "hour",
            "weekday",
            "avg_speed_kmph",
            "median_speed_kmph",
            "observations",
            "vehicles",
        ],
        "headway_regularity": [
            "route_id",
            "direction_id",
            "hour",
            "headways",
            "mean_headway_s",
            "headway_cov",
            "bunching_rate",
        ],
        "route_stop_delay": [
            "route_id",
            "direction_id",
            "stop_sequence",
            "avg_delay_s",
            "p90_delay_s",
            "observations",
        ],
    }
    for name, cols in optional.items():
        if table_exists(spark, settings.table_path("gold", name)):
            plan.append((name, cols, _rows(read("gold", name), cols)))
        else:
            log.info("gold.%s not built yet (run make performance); skipping", name)

    if table_exists(spark, settings.table_path("gold", "ward_coverage")):
        plan.append(
            (
                "ward_coverage",
                WARD_COLS,
                list(ward_coverage(read("gold", "ward_coverage"), read("silver", "wards"))),
            )
        )
    else:
        log.info("gold.ward_coverage not built yet (run make wards); skipping")

    if table_exists(spark, settings.table_path("gold", "metro_station_access")):
        plan.append(
            ("metro_lines", METRO_LINE_COLS, metro_line_rows(read("silver", "metro_lines")))
        )
        plan.append(
            (
                "metro_stations",
                METRO_STATION_COLS,
                metro_station_rows(read("gold", "metro_station_access")),
            )
        )
    else:
        log.info("gold.metro_station_access not built yet (run make metro); skipping")

    counts: dict[str, int] = {}
    with psycopg.connect(dsn) as conn:
        missing = conn.execute("SELECT to_regclass('serving.routes') IS NULL").fetchone()
        if missing and missing[0]:
            raise RuntimeError("serving tables are missing: run `make db-migrate` first")
        for table, cols, rows in plan:
            counts[table] = replace_table(conn, table, cols, rows)
        conn.execute(
            "INSERT INTO serving.pipeline_runs"
            " (job_name, status, finished_at, rows_written, details)"
            " VALUES ('export_serving', 'success', now(), %s, %s)",
            (sum(counts.values()), Jsonb(counts)),
        )
    return counts


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = load_settings()
    spark = get_spark("export_serving", settings)
    try:
        run(spark, settings, dsn_from_env())
    finally:
        spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
