"""Gold: service performance marts computed from observed (silver) GPS.

Why batch, not streaming: these questions are about patterns over hours and days ("how regular
is route 500-D between 8 and 9 am?", "which corridors crawl on weekday evenings?"). A nightly
recompute over silver GPS is simpler, cheaper and easier to backfill than keeping that state
in a stream. Each run overwrites the marts atomically, so it is idempotent.

Tables:
* gold.corridor_speed_hourly - H3 cell (res 8) x hour x weekday: average road speed.
* gold.headway_regularity    - route x direction x hour: mean headway, CoV, bunching rate,
                               measured where buses pass the midpoint of their trip.
* gold.route_stop_delay      - route x direction x stop sequence: average and p90 delay
                               (the Route Health page's stop-by-stop delay strip).

Usage:
    python -m jobs.gold_performance [--days 7]
"""

from __future__ import annotations

import argparse
import logging
import sys

from pyspark.sql import Column, DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from common.config import Settings, load_settings
from common.delta_io import overwrite_table, table_exists
from common.spark_session import get_spark

log = logging.getLogger("gold_performance")

# A headway shorter than this fraction of the hour's mean headway counts as bunched.
BUNCHED_FRACTION = 0.25


def _local(col: str) -> Column:
    """Timestamp column read in local time.

    get_spark pins spark.sql.session.timeZone to Asia/Kolkata, so hour(), to_date() and
    dayofweek() already answer in IST; shifting again with from_utc_timestamp would be wrong.
    """
    return F.col(col)


def build_corridor_speed_hourly(gps: DataFrame) -> DataFrame:
    """Average speed per H3 cell, hour of day and weekday (1 = Monday ... 7 = Sunday).

    Rows where the bus is at a stop are excluded: dwell time is not road speed.
    """
    local = _local("event_ts")
    return (
        gps.where(F.col("h3_cell").isNotNull() & ~F.col("near_stop"))
        .withColumn("hour", F.hour(local))
        .withColumn("weekday", (F.dayofweek(local) + 5) % 7 + 1)
        .groupBy("h3_cell", "hour", "weekday")
        .agg(
            F.round(F.avg("speed_kmph"), 2).alias("avg_speed_kmph"),
            F.round(F.percentile_approx("speed_kmph", 0.5), 2).alias("median_speed_kmph"),
            F.count("*").alias("observations"),
            F.countDistinct("vehicle_id").alias("vehicles"),
        )
        .withColumn("_built_at", F.current_timestamp())
    )


def build_midpoint_passes(gps: DataFrame, shape_lines: DataFrame, trips: DataFrame) -> DataFrame:
    """When each trip crossed the midpoint of its shape (one row per trip per service day)."""
    mid = trips.select("trip_id", "shape_id").join(
        shape_lines.select("shape_id", (F.col("shape_dist_max_m") / 2).alias("mid_m")), "shape_id"
    )
    past_mid = F.col("dist_along_shape_m") >= F.col("mid_m")
    return (
        gps.where(F.col("matched_trip") & ~F.col("off_route"))
        .join(F.broadcast(mid), "trip_id")
        .groupBy(
            "route_id",
            "direction_id",
            "trip_id",
            F.to_date(_local("event_ts")).alias("service_date"),
        )
        .agg(
            F.min(F.when(past_mid, F.col("event_ts"))).alias("pass_ts"),
            F.min(F.when(~past_mid, F.col("event_ts"))).alias("_first_before_mid"),
        )
        # Only real crossings: a bus first seen already past the midpoint (e.g. when the
        # feed starts mid-trip) would otherwise get a fake pass time and fake bunching.
        .where(F.col("pass_ts").isNotNull() & (F.col("_first_before_mid") < F.col("pass_ts")))
        .drop("_first_before_mid")
    )


def build_headway_regularity(passes: DataFrame) -> DataFrame:
    """Headway statistics per route, direction and hour of day.

    CoV (std / mean of headways) is the standard regularity measure: 0 is perfectly even;
    above ~0.5 riders experience bunching and long gaps.
    """
    w = Window.partitionBy("route_id", "direction_id", "service_date").orderBy("pass_ts")
    headways = (
        passes.withColumn("prev_ts", F.lag("pass_ts").over(w))
        .where(F.col("prev_ts").isNotNull())
        .withColumn("headway_s", F.col("pass_ts").cast("long") - F.col("prev_ts").cast("long"))
        .withColumn("hour", F.hour(_local("pass_ts")))
    )
    stats = headways.groupBy("route_id", "direction_id", "hour").agg(
        F.count("*").alias("headways"),
        F.avg("headway_s").alias("mean_headway_s"),
        F.stddev_pop("headway_s").alias("std_headway_s"),
    )
    bunched = (
        headways.join(stats, ["route_id", "direction_id", "hour"])
        .groupBy("route_id", "direction_id", "hour")
        .agg(
            F.avg(
                (F.col("headway_s") < F.col("mean_headway_s") * BUNCHED_FRACTION).cast("double")
            ).alias("bunching_rate")
        )
    )
    return (
        stats.join(bunched, ["route_id", "direction_id", "hour"])
        .select(
            "route_id",
            "direction_id",
            "hour",
            "headways",
            F.round("mean_headway_s", 1).alias("mean_headway_s"),
            F.round(
                F.when(
                    F.col("mean_headway_s") > 0, F.col("std_headway_s") / F.col("mean_headway_s")
                ),
                3,
            ).alias("headway_cov"),
            F.round("bunching_rate", 3).alias("bunching_rate"),
        )
        .withColumn("_built_at", F.current_timestamp())
    )


def build_route_stop_delay(gps: DataFrame) -> DataFrame:
    """Delay by stop along each route (for the stop-by-stop delay strip)."""
    return (
        gps.where(F.col("matched_trip") & F.col("schedule_deviation_s").isNotNull())
        .groupBy("route_id", "direction_id", "current_stop_sequence")
        .agg(
            F.round(F.avg("schedule_deviation_s"), 1).alias("avg_delay_s"),
            F.percentile_approx("schedule_deviation_s", 0.9).alias("p90_delay_s"),
            F.count("*").alias("observations"),
        )
        .withColumnRenamed("current_stop_sequence", "stop_sequence")
        .withColumn("_built_at", F.current_timestamp())
    )


def run(spark: SparkSession, settings: Settings, days: int) -> dict[str, int]:
    """Recompute all performance marts from the last `days` of silver GPS."""
    gps_path = settings.table_path("silver", "vehicle_positions")
    if not table_exists(spark, gps_path):
        log.warning("silver.vehicle_positions does not exist yet: run the stream first")
        return {}
    gps = (
        spark.read.format("delta")
        .load(gps_path)
        .where(F.col("event_date") >= F.date_sub(F.current_date(), days))
    )

    def silver(name: str) -> DataFrame:
        return spark.read.format("delta").load(settings.table_path("silver", name))

    marts = {
        "corridor_speed_hourly": build_corridor_speed_hourly(gps),
        "headway_regularity": build_headway_regularity(
            build_midpoint_passes(gps, silver("shape_lines"), silver("trips"))
        ),
        "route_stop_delay": build_route_stop_delay(gps),
    }
    counts: dict[str, int] = {}
    for name, df in marts.items():
        path = settings.table_path("gold", name)
        overwrite_table(df, path)
        counts[name] = spark.read.format("delta").load(path).count()
        log.info("gold.%s = %d rows", name, counts[name])
    return counts


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Build gold performance marts from silver GPS")
    parser.add_argument("--days", type=int, default=7, help="How many days of GPS to use")
    args = parser.parse_args(argv)
    settings = load_settings()
    spark = get_spark("gold_performance", settings)
    try:
        run(spark, settings, args.days)
    finally:
        spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
