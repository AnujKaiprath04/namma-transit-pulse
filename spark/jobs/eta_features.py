"""Gold: one row per bus per stop-to-stop segment, timed from GPS (the ETA model's training set).

Why a mart and not features computed inside training: the same table answers "how long does
this segment really take at 6 pm?" for analysis, feeds the model, and can be checked by Great
Expectations like every other gold table. Training then stays a small, fast pandas step.

How: silver GPS is grouped per bus trip run (vehicle, trip, service day). For each run,
`common.eta.stop_crossing_times` interpolates when the bus passed each stop of its trip, and
consecutive crossings become segment rows with the features in `common.eta.FEATURES`.
The table is overwritten each run, so re-running is idempotent.

Usage:
    python -m jobs.eta_features [--days 14]
"""

from __future__ import annotations

import argparse
import logging
import sys

import numpy as np
import pandas as pd
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql import types as T

from common.config import Settings, load_settings
from common.delta_io import overwrite_table, table_exists
from common.eta import day_type, service_class_code, stop_crossing_times, valid_segment
from common.spark_session import get_spark

log = logging.getLogger("eta_features")

IST_OFFSET_S = 19800

SEGMENT_SCHEMA = T.StructType(
    [
        T.StructField("route_id", T.StringType(), False),
        T.StructField("direction_id", T.IntegerType(), True),
        T.StructField("trip_id", T.StringType(), False),
        T.StructField("vehicle_id", T.StringType(), False),
        T.StructField("from_seq", T.IntegerType(), False),
        T.StructField("to_seq", T.IntegerType(), False),
        T.StructField("from_stop_id", T.StringType(), False),
        T.StructField("to_stop_id", T.StringType(), False),
        T.StructField("entry_epoch_s", T.DoubleType(), False),
        T.StructField("travel_s", T.DoubleType(), False),
        T.StructField("seg_length_m", T.DoubleType(), False),
        T.StructField("sched_s", T.DoubleType(), False),
        T.StructField("hour", T.IntegerType(), False),
        T.StructField("weekday", T.IntegerType(), False),
        T.StructField("day_type", T.IntegerType(), False),
        T.StructField("seq_frac", T.DoubleType(), False),
        T.StructField("mid_lat", T.DoubleType(), False),
        T.StructField("mid_lon", T.DoubleType(), False),
        T.StructField("service_class_code", T.IntegerType(), False),
        T.StructField("entry_delay_s", T.DoubleType(), False),
    ]
)


def segments_for_run(pings: pd.DataFrame, stops: pd.DataFrame, service_code: int) -> pd.DataFrame:
    """Segment rows for one bus trip run.

    `pings`: epoch_s, dist_m, deviation_s (one bus, one trip). `stops`: the trip's stop_times
    joined with stop coordinates, ordered by stop_sequence (stop_sequence, stop_id, dist_m,
    arrival_s, lat, lon).
    """
    stops = stops.sort_values("stop_sequence").reset_index(drop=True)
    crossed = stop_crossing_times(pings["dist_m"], pings["epoch_s"], stops["dist_m"])
    order = np.argsort(pings["epoch_s"].to_numpy(), kind="stable")
    t_sorted = pings["epoch_s"].to_numpy(dtype=float)[order]
    dev_sorted = pings["deviation_s"].to_numpy(dtype=float)[order]
    n = len(stops)
    rows = []
    for k in range(n - 1):
        t0, t1 = crossed[k], crossed[k + 1]
        if np.isnan(t0) or np.isnan(t1):
            continue
        length = float(stops.at[k + 1, "dist_m"] - stops.at[k, "dist_m"])
        travel = float(t1 - t0)
        if not valid_segment(length, travel):
            continue
        local = pd.Timestamp(t0 + IST_OFFSET_S, unit="s")
        rows.append(
            {
                "from_seq": int(stops.at[k, "stop_sequence"]),
                "to_seq": int(stops.at[k + 1, "stop_sequence"]),
                "from_stop_id": str(stops.at[k, "stop_id"]),
                "to_stop_id": str(stops.at[k + 1, "stop_id"]),
                "entry_epoch_s": float(t0),
                "travel_s": travel,
                "seg_length_m": length,
                "sched_s": float(max(stops.at[k + 1, "arrival_s"] - stops.at[k, "arrival_s"], 0)),
                "hour": int(local.hour),
                "weekday": int(local.day_of_week) + 1,
                "day_type": day_type(int(local.day_of_week) + 1),
                "seq_frac": k / max(n - 1, 1),
                "mid_lat": float((stops.at[k, "lat"] + stops.at[k + 1, "lat"]) / 2),
                "mid_lon": float((stops.at[k, "lon"] + stops.at[k + 1, "lon"]) / 2),
                "service_class_code": service_code,
                "entry_delay_s": float(np.interp(t0, t_sorted, dev_sorted)),
            }
        )
    return pd.DataFrame(rows)


def build_segment_travel_times(
    spark: SparkSession,
    gps: DataFrame,
    stop_times: DataFrame,
    stops: DataFrame,
    routes: DataFrame,
) -> DataFrame:
    """Time every observed stop-to-stop segment in `gps`."""
    runs = gps.where(
        F.col("matched_trip")
        & ~F.col("off_route")
        & F.col("dist_along_shape_m").isNotNull()
        & F.col("trip_id").isNotNull()
    ).select(
        "vehicle_id",
        "trip_id",
        "route_id",
        "direction_id",
        F.col("event_date").alias("service_date"),
        F.col("event_ts").cast("double").alias("epoch_s"),
        F.col("dist_along_shape_m").alias("dist_m"),
        F.coalesce(F.col("schedule_deviation_s"), F.lit(0)).cast("double").alias("deviation_s"),
    )
    # Only the trips that were observed: a few thousand trips x ~40 stops, small enough to
    # broadcast to every task as a plain dict.
    trip_stops = (
        stop_times.join(runs.select("trip_id").distinct(), "trip_id")
        .join(
            stops.select("stop_id", F.col("stop_lat").alias("lat"), F.col("stop_lon").alias("lon")),
            "stop_id",
        )
        .select(
            "trip_id",
            "stop_sequence",
            "stop_id",
            F.col("shape_dist_m").alias("dist_m"),
            "arrival_s",
            "lat",
            "lon",
        )
        .where(F.col("dist_m").isNotNull())
        .toPandas()
    )
    stops_by_trip = {tid: grp for tid, grp in pd.DataFrame(trip_stops).groupby("trip_id")}
    classes = {
        r["route_id"]: service_class_code(r["service_class"])
        for r in routes.select("route_id", "service_class").collect()
    }
    by_trip = spark.sparkContext.broadcast(stops_by_trip)
    by_route = spark.sparkContext.broadcast(classes)

    def per_run(keys: tuple[object, ...], pdf: pd.DataFrame) -> pd.DataFrame:
        vehicle_id, trip_id, route_id, direction_id, _ = keys
        trip = by_trip.value.get(trip_id)
        if trip is None or len(pdf) < 2:
            return pd.DataFrame(columns=SEGMENT_SCHEMA.fieldNames())
        seg = segments_for_run(pdf, trip, by_route.value.get(route_id, -1))
        if seg.empty:
            return pd.DataFrame(columns=SEGMENT_SCHEMA.fieldNames())
        seg.insert(0, "vehicle_id", vehicle_id)
        seg.insert(0, "trip_id", trip_id)
        seg.insert(0, "direction_id", direction_id)
        seg.insert(0, "route_id", route_id)
        return seg[SEGMENT_SCHEMA.fieldNames()]

    timed = runs.groupBy(
        "vehicle_id", "trip_id", "route_id", "direction_id", "service_date"
    ).applyInPandas(per_run, schema=SEGMENT_SCHEMA)
    return timed.withColumn("entry_ts", F.col("entry_epoch_s").cast("timestamp")).withColumn(
        "service_date", F.to_date("entry_ts")
    )


def run(spark: SparkSession, settings: Settings, days: int) -> int:
    """Rebuild gold.segment_travel_times from the last `days` of silver GPS."""
    gps_path = settings.table_path("silver", "vehicle_positions")
    if not table_exists(spark, gps_path):
        log.warning("silver.vehicle_positions does not exist yet: run the stream first")
        return 0

    def silver(name: str) -> DataFrame:
        return spark.read.format("delta").load(settings.table_path("silver", name))

    gps = silver("vehicle_positions").where(
        F.col("event_date") >= F.date_sub(F.current_date(), days)
    )
    segments = build_segment_travel_times(
        spark, gps, silver("stop_times"), silver("stops"), silver("routes")
    )
    path = settings.table_path("gold", "segment_travel_times")
    overwrite_table(segments, path, partition_by=["service_date"])
    count = spark.read.format("delta").load(path).count()
    log.info("gold.segment_travel_times = %d rows", count)
    return count


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Time stop-to-stop segments from silver GPS")
    parser.add_argument("--days", type=int, default=14, help="How many days of GPS to use")
    args = parser.parse_args(argv)
    settings = load_settings()
    spark = get_spark("eta_features", settings)
    try:
        run(spark, settings, args.days)
    finally:
        spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
