"""Gold: network-level marts built from the scheduled (static GTFS) network.

Why: the Network page and the route picker need small, pre-aggregated tables (5k routes,
~10k stops x 24 hours), not 2M stop_times rows per request. These marts are recomputed in full
from silver every run and written with an atomic overwrite, so re-runs are idempotent.

Tables:
* gold.trip_stats             - one row per trip: start/end, duration, distance, speed.
* gold.route_summary          - stops, length, trips/day, first/last departure, avg speed.
* gold.stop_service_frequency - scheduled departures per stop x day type x hour.

"Weekday" means Wednesday service: a mid-week day avoids Monday/Friday-only variants.

Usage:
    python -m jobs.gold_network
"""

from __future__ import annotations

import logging
import sys

from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from common.config import Settings, load_settings
from common.delta_io import overwrite_table
from common.gtfs_time import seconds_to_hhmm
from common.spark_session import get_spark

log = logging.getLogger("gold_network")

# Scheduled average speeds above this are timetable artefacts, not real buses.
MAX_PLAUSIBLE_SPEED_KMPH = 80.0
DAY_TYPES = {"weekday": "wednesday", "saturday": "saturday", "sunday": "sunday"}


def build_trip_stats(stop_times: DataFrame) -> DataFrame:
    """Aggregate stop_times to one row per trip."""
    stats = stop_times.groupBy("trip_id").agg(
        F.count("*").alias("n_stops"),
        F.min("departure_s").alias("start_s"),
        F.max("arrival_s").alias("end_s"),
        (F.max("shape_dist_m") - F.min("shape_dist_m")).alias("distance_m"),
    )
    duration = F.col("end_s") - F.col("start_s")
    speed = F.col("distance_m") / duration * F.lit(3.6)
    return stats.withColumn("duration_s", duration).withColumn(
        "scheduled_speed_kmph",
        F.when((duration > 0) & (F.col("distance_m") > 0), F.round(speed, 2)),
    )


def build_route_summary(
    routes: DataFrame,
    trips: DataFrame,
    calendar: DataFrame,
    trip_stats: DataFrame,
    stop_times: DataFrame,
    shape_lines: DataFrame,
) -> DataFrame:
    """One row per route with the KPIs the route picker and Network page show."""
    trips_cal = trips.join(
        calendar.select("service_id", "wednesday", "days_per_week"), "service_id", "left"
    ).join(trip_stats, "trip_id", "left")

    plausible = F.col("scheduled_speed_kmph") <= MAX_PLAUSIBLE_SPEED_KMPH
    per_route = trips_cal.groupBy("route_id").agg(
        F.countDistinct("trip_id").alias("trips_total"),
        F.sum(F.when(F.col("wednesday"), 1).otherwise(0)).alias("trips_per_weekday"),
        F.round(F.sum(F.coalesce("days_per_week", F.lit(0))) / 7.0, 1).alias("avg_trips_per_day"),
        F.countDistinct("direction_id").alias("n_directions"),
        F.min("start_s").alias("first_departure_s"),
        F.max("start_s").alias("last_departure_s"),
        F.round(F.avg(F.when(plausible, F.col("scheduled_speed_kmph"))), 2).alias(
            "avg_scheduled_speed_kmph"
        ),
        F.round(F.avg("duration_s") / 60.0, 1).alias("avg_trip_duration_min"),
    )

    stops_per_route = (
        stop_times.select("trip_id", "stop_id")
        .join(trips.select("trip_id", "route_id"), "trip_id")
        .groupBy("route_id")
        .agg(F.countDistinct("stop_id").alias("stops_count"))
    )

    # Primary shape per (route, direction) = the shape used by the most trips.
    shape_use = trips.groupBy("route_id", "direction_id", "shape_id").agg(F.count("*").alias("n"))
    rank = Window.partitionBy("route_id", "direction_id").orderBy(
        F.col("n").desc(), F.col("shape_id")
    )
    primary = (
        shape_use.withColumn("rk", F.row_number().over(rank))
        .where("rk = 1")
        .join(shape_lines.select("shape_id", "length_m"), "shape_id", "left")
        .groupBy("route_id")
        .agg(
            F.round(F.avg("length_m") / 1000.0, 2).alias("length_km"),
            F.first("shape_id").alias("primary_shape_id"),
        )
    )

    return (
        routes.select(
            "route_id",
            "route_short_name",
            "route_long_name",
            "service_class",
            "has_mobile_ticketing",
        )
        .join(per_route, "route_id", "left")
        .join(stops_per_route, "route_id", "left")
        .join(primary, "route_id", "left")
        .withColumn("first_departure", seconds_to_hhmm(F.col("first_departure_s")))
        .withColumn("last_departure", seconds_to_hhmm(F.col("last_departure_s")))
        .withColumn("_built_at", F.current_timestamp())
    )


def build_stop_service_frequency(
    stop_times: DataFrame, trips: DataFrame, calendar: DataFrame, stops: DataFrame
) -> DataFrame:
    """Scheduled departures per stop, day type and hour of day (0-23, after-midnight wrapped)."""
    day_type = F.explode(
        F.array_compact(
            F.array(*[F.when(F.col(col), F.lit(name)) for name, col in DAY_TYPES.items()])
        )
    )
    trip_days = trips.join(calendar, "service_id").select(
        "trip_id", "route_id", day_type.alias("day_type")
    )
    freq = (
        stop_times.where(F.col("departure_s").isNotNull())
        .select(
            "trip_id",
            "stop_id",
            (F.floor(F.col("departure_s") / 3600) % 24).cast("int").alias("hour"),
        )
        .join(trip_days, "trip_id")
        .groupBy("stop_id", "day_type", "hour")
        .agg(
            F.count("*").alias("departures"),
            F.countDistinct("route_id").alias("routes_serving"),
        )
    )
    return freq.join(
        stops.select("stop_id", "stop_name", "stop_name_kn", "stop_lat", "stop_lon"),
        "stop_id",
        "left",
    ).withColumn("_built_at", F.current_timestamp())


def run(spark: SparkSession, settings: Settings) -> dict[str, int]:
    """Build all network gold tables from silver; returns row counts."""

    def silver(name: str) -> DataFrame:
        return spark.read.format("delta").load(settings.table_path("silver", name))

    stop_times = silver("stop_times")
    trips = silver("trips")
    calendar = silver("calendar")

    trip_stats_path = settings.table_path("gold", "trip_stats")
    overwrite_table(
        build_trip_stats(stop_times).withColumn("_built_at", F.current_timestamp()), trip_stats_path
    )
    trip_stats = spark.read.format("delta").load(trip_stats_path).drop("_built_at")

    marts = {
        "route_summary": build_route_summary(
            silver("routes"), trips, calendar, trip_stats, stop_times, silver("shape_lines")
        ),
        "stop_service_frequency": build_stop_service_frequency(
            stop_times, trips, calendar, silver("stops")
        ),
    }
    counts = {"trip_stats": trip_stats.count()}
    for name, df in marts.items():
        path = settings.table_path("gold", name)
        overwrite_table(df, path)
        counts[name] = spark.read.format("delta").load(path).count()
    for name, n in counts.items():
        log.info("gold.%s = %s rows", name, n)
    return counts


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = load_settings()
    spark = get_spark("gold_network", settings)
    try:
        run(spark, settings)
    finally:
        spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
