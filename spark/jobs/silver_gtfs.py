"""Silver: clean, typed, deduplicated GTFS for the latest feed version.

Why: bronze is raw strings; every consumer (simulator, gold marts, API) needs the same typed
view, with the same answers to the awkward questions: times past 24:00, Kannada names, the
odd "Mobile ticketing; Ordinary" route_desc, stops outside the city. Those rules live here,
once, as small pure functions (bronze DataFrame in, silver DataFrame out) so they are unit
tested without the real feed.

Usage:
    python -m jobs.silver_gtfs [--feed-version 20261204]
"""

from __future__ import annotations

import argparse
import logging
import sys

from pyspark.sql import Column, DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from common.config import Settings, load_settings
from common.delta_io import merge_upsert, overwrite_table, table_exists
from common.geo import haversine_m_col, in_bengaluru_bbox
from common.gtfs_time import gtfs_time_to_seconds
from common.schemas import SILVER_KEYS
from common.spark_session import get_spark

log = logging.getLogger("silver_gtfs")

MOBILE_TICKETING = "Mobile ticketing"
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _blank_to_null(col_name: str) -> Column:
    c = F.trim(F.col(col_name))
    return F.when(c == "", None).otherwise(c)


def transform_routes(routes: DataFrame) -> DataFrame:
    """Type routes and split `route_desc` into ticketing flag and service classes.

    "Mobile ticketing; Ordinary; Ordinary Express" ->
    has_mobile_ticketing=True, service_types=[Ordinary, Ordinary Express],
    service_class=Ordinary (first listed class, used for colour-coding in the UI).
    """
    parts = F.transform(F.split(F.coalesce(F.col("route_desc"), F.lit("")), ";"), F.trim)
    service_types = F.filter(parts, lambda p: (p != "") & (p != MOBILE_TICKETING))
    return (
        routes.select(
            F.trim("route_id").alias("route_id"),
            _blank_to_null("agency_id").alias("agency_id"),
            F.trim("route_short_name").alias("route_short_name"),
            F.trim("route_long_name").alias("route_long_name"),
            _blank_to_null("route_desc").alias("route_desc"),
            F.col("route_type").cast("int").alias("route_type"),
            F.array_contains(parts, MOBILE_TICKETING).alias("has_mobile_ticketing"),
            service_types.alias("service_types"),
            F.coalesce(service_types.getItem(0), F.lit("Unknown")).alias("service_class"),
            "_feed_version",
        )
        .where(F.col("route_id").isNotNull() & (F.col("route_id") != ""))
        .dropDuplicates(["route_id"])
    )


def transform_stops(stops: DataFrame, translations: DataFrame | None) -> DataFrame:
    """Type stops, add Kannada names and a Bengaluru bounding-box flag."""
    typed = stops.select(
        F.trim("stop_id").alias("stop_id"),
        _blank_to_null("stop_code").alias("stop_code"),
        F.trim("stop_name").alias("stop_name"),
        F.col("stop_lat").cast("double").alias("stop_lat"),
        F.col("stop_lon").cast("double").alias("stop_lon"),
        _blank_to_null("zone_id").alias("zone_id"),
        "_feed_version",
    ).where(F.col("stop_id").isNotNull() & F.col("stop_lat").isNotNull())

    if translations is not None:
        kn = (
            translations.where(
                (F.col("table_name") == "stops")
                & (F.col("field_name") == "stop_name")
                & (F.col("language") == "kn")
            )
            .select(
                F.trim("record_id").alias("stop_id"),
                F.trim("translation").alias("stop_name_kn"),
            )
            .dropDuplicates(["stop_id"])
        )
        typed = typed.join(kn, "stop_id", "left")
    else:
        typed = typed.withColumn("stop_name_kn", F.lit(None).cast("string"))

    return typed.withColumn(
        "in_bengaluru_bbox", in_bengaluru_bbox(F.col("stop_lat"), F.col("stop_lon"))
    ).dropDuplicates(["stop_id"])


def transform_trips(trips: DataFrame) -> DataFrame:
    """Type trips; `direction_id` becomes an int (0/1)."""
    return trips.select(
        F.trim("trip_id").alias("trip_id"),
        F.trim("route_id").alias("route_id"),
        F.trim("service_id").alias("service_id"),
        _blank_to_null("trip_headsign").alias("trip_headsign"),
        F.col("direction_id").cast("int").alias("direction_id"),
        F.trim("shape_id").alias("shape_id"),
        "_feed_version",
    ).dropDuplicates(["trip_id"])


def transform_calendar(calendar: DataFrame) -> DataFrame:
    """Type calendar: weekday flags to booleans, dates to DATE, plus a days-per-week count."""
    flags = [(F.col(d).cast("int") == 1).alias(d) for d in WEEKDAYS]
    out = calendar.select(
        F.trim("service_id").alias("service_id"),
        *flags,
        F.to_date("start_date", "yyyyMMdd").alias("start_date"),
        F.to_date("end_date", "yyyyMMdd").alias("end_date"),
        "_feed_version",
    )
    days = sum((F.col(d).cast("int") for d in WEEKDAYS), F.lit(0))
    return out.withColumn("days_per_week", days).dropDuplicates(["service_id"])


def transform_stop_times(stop_times: DataFrame) -> DataFrame:
    """Convert GTFS clock strings (which can exceed 24:00) to seconds since service-day start."""
    return (
        stop_times.select(
            F.trim("trip_id").alias("trip_id"),
            F.col("stop_sequence").cast("int").alias("stop_sequence"),
            F.trim("stop_id").alias("stop_id"),
            gtfs_time_to_seconds(F.col("arrival_time")).alias("arrival_s"),
            gtfs_time_to_seconds(F.col("departure_time")).alias("departure_s"),
            F.col("shape_dist_traveled").cast("double").alias("shape_dist_m"),
            F.col("timepoint").cast("int").alias("timepoint"),
            "_feed_version",
        )
        .where(F.col("trip_id").isNotNull() & F.col("stop_sequence").isNotNull())
        .dropDuplicates(["trip_id", "stop_sequence"])
    )


def transform_shapes(shapes: DataFrame) -> DataFrame:
    """Type shape points (one row per point, ordered by `shape_pt_sequence`)."""
    return (
        shapes.select(
            F.trim("shape_id").alias("shape_id"),
            F.col("shape_pt_sequence").cast("int").alias("shape_pt_sequence"),
            F.col("shape_pt_lat").cast("double").alias("lat"),
            F.col("shape_pt_lon").cast("double").alias("lon"),
            F.col("shape_dist_traveled").cast("double").alias("shape_dist_m"),
            "_feed_version",
        )
        .where(F.col("lat").isNotNull() & F.col("lon").isNotNull())
        .dropDuplicates(["shape_id", "shape_pt_sequence"])
    )


def build_shape_lines(shape_points: DataFrame) -> DataFrame:
    """One row per shape: point count, geometric length and a WKT LineString.

    `length_m` is measured with haversine on the points (geometry is the truth); the feed's
    own `shape_dist_traveled` maximum is kept beside it for comparison and QA.
    """
    w = Window.partitionBy("shape_id").orderBy("shape_pt_sequence")
    with_seg = shape_points.withColumn(
        "seg_m",
        F.coalesce(
            haversine_m_col(F.lag("lat").over(w), F.lag("lon").over(w), F.col("lat"), F.col("lon")),
            F.lit(0.0),
        ),
    )
    pts = F.array_sort(F.collect_list(F.struct("shape_pt_sequence", "lon", "lat")))
    coords = F.transform(
        pts, lambda p: F.concat_ws(" ", p["lon"].cast("string"), p["lat"].cast("string"))
    )
    return with_seg.groupBy("shape_id", "_feed_version").agg(
        F.count("*").alias("n_points"),
        F.round(F.sum("seg_m"), 1).alias("length_m"),
        F.max("shape_dist_m").alias("shape_dist_max_m"),
        F.concat(F.lit("LINESTRING("), F.concat_ws(", ", coords), F.lit(")")).alias("wkt"),
    )


def latest_feed_version(spark: SparkSession, settings: Settings) -> str:
    """Pick the most recently ingested feed version in bronze."""
    row = (
        spark.read.format("delta")
        .load(settings.table_path("bronze", "gtfs_routes"))
        .groupBy("_feed_version")
        .agg(F.max("_ingested_at").alias("ts"))
        .orderBy(F.col("ts").desc())
        .first()
    )
    if row is None:
        raise RuntimeError("bronze.gtfs_routes is empty; run bronze_gtfs first")
    return str(row["_feed_version"])


def run(spark: SparkSession, settings: Settings, feed_version: str) -> dict[str, int]:
    """Build every silver GTFS table for `feed_version`; returns row counts."""

    def bronze(name: str) -> DataFrame | None:
        path = settings.table_path("bronze", f"gtfs_{name}")
        if not table_exists(spark, path):
            return None
        return spark.read.format("delta").load(path).where(F.col("_feed_version") == feed_version)

    def required(name: str) -> DataFrame:
        df = bronze(name)
        if df is None:
            raise RuntimeError(f"bronze.gtfs_{name} missing")
        return df

    shape_points = transform_shapes(required("shapes"))
    outputs: dict[str, tuple[DataFrame, bool]] = {
        # name: (dataframe, use MERGE)  - small dims are merged, big facts are overwritten.
        "routes": (transform_routes(required("routes")), True),
        "stops": (transform_stops(required("stops"), bronze("translations")), True),
        "trips": (transform_trips(required("trips")), True),
        "calendar": (transform_calendar(required("calendar")), True),
        "stop_times": (transform_stop_times(required("stop_times")), False),
        "shapes": (shape_points, False),
        "shape_lines": (build_shape_lines(shape_points), False),
    }

    counts: dict[str, int] = {}
    for name, (df, use_merge) in outputs.items():
        path = settings.table_path("silver", name)
        if use_merge:
            merge_upsert(spark, df, path, SILVER_KEYS[name])
        else:
            overwrite_table(df, path)
        counts[name] = spark.read.format("delta").load(path).count()
        log.info("silver.%s = %s rows", name, counts[name])
    return counts


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Build silver GTFS tables")
    parser.add_argument("--feed-version", help="Defaults to the latest ingested version")
    args = parser.parse_args(argv)

    settings = load_settings()
    spark = get_spark("silver_gtfs", settings)
    try:
        version = args.feed_version or latest_feed_version(spark, settings)
        log.info("Building silver for feed version %s", version)
        run(spark, settings, version)
    finally:
        spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
