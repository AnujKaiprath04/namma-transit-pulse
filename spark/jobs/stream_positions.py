"""Streaming: Kafka GPS positions -> Delta bronze/silver, live state, alerts, congestion.

Why three queries on one Kafka source:

1. **bronze** - raw JSON plus Kafka metadata, appended to Delta exactly as received. Replayable
   history, written by Spark's built-in Delta sink (checkpointed, exactly-once).
2. **live** - `foreachBatch`: validate, map-match each bus onto its shape, compute schedule
   deviation, then write silver GPS (Delta, idempotent per batch id), upsert Postgres
   `live_vehicles`, and raise bunching/stall alerts to Postgres and Kafka `bmtc.alerts`.
3. **congestion** - a native Structured Streaming 5-minute tumbling window per H3 cell with a
   2-minute watermark; closed windows go to `gold.congestion_5min` and slow cells become
   congestion alerts.

Each query has its own checkpoint, so they fail and recover independently.

Usage:
    python -m jobs.stream_positions [--starting-offsets earliest]
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from collections import OrderedDict
from typing import Any, cast

import pandas as pd
import psycopg
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import StringType

from common.config import Settings, load_settings
from common.live_logic import (
    VALID_LAT,
    VALID_LON,
    ReferenceData,
    StallTracker,
    alert_to_json,
    congestion_alerts,
    detect_bunching,
    enrich,
    latest_per_vehicle,
    validate,
)
from common.reference import load_reference
from common.schemas import VEHICLE_POSITION_SCHEMA
from common.serving import dsn_from_env, record_batch, upsert_alerts, upsert_live_vehicles
from common.spark_session import get_spark

log = logging.getLogger("stream_positions")

TRIGGER = os.getenv("STREAM_TRIGGER", "10 seconds")
WATERMARK = "2 minutes"
CONGESTION_WINDOW = "5 minutes"

SILVER_COLUMNS = [
    "vehicle_id", "trip_id", "route_id", "route_short_name", "direction_id", "lat", "lon",
    "bearing", "speed_kmph", "current_stop_sequence", "current_status", "occupancy_status",
    "timestamp", "event_ts", "matched_trip", "dist_along_shape_m", "offset_m", "off_route",
    "schedule_deviation_s", "near_stop", "h3_cell", "kafka_partition", "kafka_offset",
]  # fmt: skip


GPS_COLUMN_TYPES: dict[str, str] = {
    **{f.name: f.dataType.simpleString() for f in VEHICLE_POSITION_SCHEMA.fields},
    "event_ts": "timestamp",
    "matched_trip": "boolean",
    "dist_along_shape_m": "double",
    "offset_m": "double",
    "off_route": "boolean",
    "schedule_deviation_s": "int",
    "near_stop": "boolean",
    "h3_cell": "string",
    "kafka_partition": "int",
    "kafka_offset": "bigint",
    "reject_reason": "string",
}


def parse_positions(raw: DataFrame) -> DataFrame:
    """Kafka records -> typed positions with event time, deduplicated within the watermark."""
    parsed = (
        raw.select(
            F.from_json(F.col("value").cast("string"), VEHICLE_POSITION_SCHEMA).alias("p"),
            F.col("partition").alias("kafka_partition"),
            F.col("offset").alias("kafka_offset"),
        )
        .select("p.*", "kafka_partition", "kafka_offset")
        .where(F.col("vehicle_id").isNotNull() & F.col("timestamp").isNotNull())
        .withColumn("event_ts", F.timestamp_seconds("timestamp"))
        .withWatermark("event_ts", WATERMARK)
    )
    keys = ["vehicle_id", "timestamp"]
    # Streaming: drop redeliveries seen within the watermark (bounded state).
    # Batch (tests, backfills): a plain dropDuplicates does the same job.
    if raw.isStreaming:
        return parsed.dropDuplicatesWithinWatermark(keys)
    return parsed.dropDuplicates(keys)


@F.pandas_udf(StringType())  # type: ignore[attr-defined, call-overload, untyped-decorator, unused-ignore]
def h3_cell_udf(lat: pd.Series, lon: pd.Series) -> pd.Series:
    import h3

    return pd.Series(
        [h3.latlng_to_cell(float(a), float(b), 8) for a, b in zip(lat, lon, strict=True)]
    )


class LiveBatchProcessor:
    """State and side effects for the `live` query (runs on the driver)."""

    def __init__(self, spark: SparkSession, settings: Settings, ref: ReferenceData) -> None:
        self.spark = spark
        self.settings = settings
        self.ref = ref
        self.stalls = StallTracker()
        self.last_dist: dict[str, float] = {}
        self.published: OrderedDict[str, None] = OrderedDict()  # alert ids sent to Kafka
        self.dsn = dsn_from_env()
        self.bootstrap = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:29092")
        self.alerts_topic = os.getenv("KAFKA_TOPIC_ALERTS", "bmtc.alerts")
        future = os.getenv("STREAM_MAX_FUTURE_S")
        self.max_future_s = float(future) if future else None

    def _write_delta(self, pdf: pd.DataFrame, table: str, batch_id: int) -> None:
        """Append to Delta, idempotently: Delta skips a (txnAppId, txnVersion) it has seen."""
        if pdf.empty:
            return
        # Cast to fixed types: pandas inference varies by batch (int32 vs int64, all-null
        # columns), and Delta rejects a type change between appends.
        sdf = self.spark.createDataFrame(pdf)
        sdf = sdf.select(
            *[
                F.col(c).cast(GPS_COLUMN_TYPES[c]).alias(c)
                for c in sdf.columns
                if c in GPS_COLUMN_TYPES
            ]
        ).withColumn("event_date", F.to_date(F.from_utc_timestamp("event_ts", "Asia/Kolkata")))
        (
            sdf.withColumn("_processed_at", F.current_timestamp())
            .write.format("delta")
            .mode("append")
            .partitionBy("event_date")
            .option("txnAppId", f"stream_positions.{table}")
            .option("txnVersion", batch_id)
            .option("mergeSchema", "true")
            .save(self.settings.table_path("silver", table))
        )

    def _publish_alerts(self, alerts: list[dict[str, Any]]) -> int:
        """Send each alert id to Kafka once (stall updates stay in Postgres only)."""
        fresh = [a for a in alerts if a["alert_id"] not in self.published]
        if not fresh:
            return 0
        rows = [(a["alert_id"], alert_to_json(a)) for a in fresh]
        (
            self.spark.createDataFrame(rows, "key string, value string")
            .write.format("kafka")
            .option("kafka.bootstrap.servers", self.bootstrap)
            .option("topic", self.alerts_topic)
            .save()
        )
        for a in fresh:
            self.published[a["alert_id"]] = None
        while len(self.published) > 50_000:
            self.published.popitem(last=False)
        return len(fresh)

    def __call__(self, batch: DataFrame, batch_id: int) -> None:
        started = time.monotonic()
        pdf = cast(pd.DataFrame, batch.toPandas())
        if pdf.empty:
            return
        pdf["event_ts"] = pd.to_datetime(pdf["timestamp"], unit="s", utc=True)

        reasons = validate(pdf, max_future_s=self.max_future_s)
        rejects = pdf[reasons != ""].assign(reject_reason=reasons[reasons != ""])
        enriched = enrich(pdf[reasons == ""], self.ref, self.last_dist)
        silver = enriched[SILVER_COLUMNS].assign(
            schedule_deviation_s=enriched["schedule_deviation_s"].astype("float64")
        )
        self._write_delta(silver, "vehicle_positions", batch_id)
        self._write_delta(rejects, "vehicle_positions_rejects", batch_id)

        latest = latest_per_vehicle(enriched)
        for row in latest.itertuples(index=False):
            if pd.notna(row.dist_along_shape_m):
                self.last_dist[str(row.vehicle_id)] = float(row.dist_along_shape_m)
        alerts = detect_bunching(latest, self.ref) + self.stalls.update(latest)

        with psycopg.connect(self.dsn, autocommit=False) as conn:
            upsert_live_vehicles(conn, latest)
            upsert_alerts(conn, alerts)
            published = self._publish_alerts(alerts)
            duration = time.monotonic() - started
            record_batch(
                conn,
                "stream_positions.live",
                len(silver),
                {
                    "batch_id": batch_id,
                    "input_rows": len(pdf),
                    "rejected_rows": len(rejects),
                    "unmatched_rows": int((~enriched["matched_trip"]).sum()),
                    "active_vehicles": len(latest),
                    "alerts": len(alerts),
                    "alerts_published": published,
                    "duration_s": round(duration, 3),
                    "rows_per_s": round(len(pdf) / duration, 1) if duration > 0 else None,
                    "max_event_ts": pdf["event_ts"].max().isoformat(),
                },
            )
        log.info(
            "batch %d: %d rows, %d rejected, %d buses, %d alerts in %.1fs",
            batch_id, len(pdf), len(rejects), len(latest), len(alerts), duration,
        )  # fmt: skip


class CongestionBatchProcessor:
    """Closed 5-minute windows -> gold.congestion_5min + congestion alerts."""

    def __init__(self, spark: SparkSession, settings: Settings, live: LiveBatchProcessor) -> None:
        self.spark = spark
        self.settings = settings
        self.live = live

    def __call__(self, batch: DataFrame, batch_id: int) -> None:
        windows = batch.select(
            "h3_cell",
            F.col("window.start").alias("window_start"),
            F.col("window.end").alias("window_end"),
            "avg_speed_kmph",
            "vehicles",
            "observations",
        )
        (
            windows.write.format("delta")
            .mode("append")
            .option("txnAppId", "stream_positions.congestion")
            .option("txnVersion", batch_id)
            .save(self.settings.table_path("gold", "congestion_5min"))
        )
        pdf = cast(pd.DataFrame, windows.toPandas())
        alerts = congestion_alerts(pdf)
        if alerts:
            with psycopg.connect(self.live.dsn) as conn:
                upsert_alerts(conn, alerts)
            self.live._publish_alerts(alerts)
        log.info("congestion batch %d: %d windows, %d alerts", batch_id, len(pdf), len(alerts))


def start(spark: SparkSession, settings: Settings, starting_offsets: str) -> list[Any]:
    """Start the three streaming queries and return their handles."""
    bootstrap = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:29092")
    topic = os.getenv("KAFKA_TOPIC_POSITIONS", "bmtc.vehicle_positions")
    checkpoints = f"{settings.lake_root.rstrip('/')}/_checkpoints/stream_positions"

    raw = (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", bootstrap)
        .option("subscribe", topic)
        .option("startingOffsets", starting_offsets)
        .option("maxOffsetsPerTrigger", int(os.getenv("STREAM_MAX_OFFSETS", "100000")))
        .option("failOnDataLoss", "false")
        .load()
    )

    bronze = raw.select(
        F.col("key").cast("string").alias("vehicle_id"),
        F.col("value").cast("string").alias("raw_json"),
        "topic",
        F.col("partition").alias("kafka_partition"),
        F.col("offset").alias("kafka_offset"),
        F.col("timestamp").alias("kafka_ts"),
        F.current_timestamp().alias("_ingested_at"),
        F.to_date(F.from_utc_timestamp(F.col("timestamp"), "Asia/Kolkata")).alias("ingest_date"),
    )
    q_bronze = (
        bronze.writeStream.queryName("bronze_positions")
        .format("delta")
        .outputMode("append")
        .partitionBy("ingest_date")
        .option("checkpointLocation", f"{checkpoints}/bronze")
        .trigger(processingTime=TRIGGER)
        .start(settings.table_path("bronze", "vehicle_positions"))
    )

    ref = load_reference(spark, settings)
    live = LiveBatchProcessor(spark, settings, ref)
    positions = parse_positions(raw)
    q_live = (
        positions.writeStream.queryName("live_positions")
        .foreachBatch(live)
        .option("checkpointLocation", f"{checkpoints}/live")
        .trigger(processingTime=TRIGGER)
        .start()
    )

    congestion = (
        positions.where(
            F.col("lat").between(*VALID_LAT)
            & F.col("lon").between(*VALID_LON)
            & F.col("speed_kmph").between(0, 80)
        )
        .withColumn("h3_cell", h3_cell_udf("lat", "lon"))
        .groupBy(F.window("event_ts", CONGESTION_WINDOW), "h3_cell")
        .agg(
            F.avg("speed_kmph").alias("avg_speed_kmph"),
            F.approx_count_distinct("vehicle_id").alias("vehicles"),
            F.count("*").alias("observations"),
        )
    )
    q_congestion = (
        congestion.writeStream.queryName("congestion_5min")
        .outputMode("append")  # emit each window once, after the watermark closes it
        .foreachBatch(CongestionBatchProcessor(spark, settings, live))
        .option("checkpointLocation", f"{checkpoints}/congestion")
        .trigger(processingTime=TRIGGER)
        .start()
    )
    return [q_bronze, q_live, q_congestion]


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description="Stream GPS positions from Kafka")
    parser.add_argument(
        "--starting-offsets",
        default=os.getenv("STREAM_STARTING_OFFSETS", "latest"),
        help="latest (default) or earliest; ignored once a checkpoint exists",
    )
    args = parser.parse_args(argv)

    settings = load_settings()
    spark = get_spark("stream_positions", settings, kafka=True)
    # RocksDB keeps window/dedup state off the JVM heap (steadier on a 16 GB laptop).
    spark.conf.set(
        "spark.sql.streaming.stateStore.providerClass",
        "org.apache.spark.sql.execution.streaming.state.RocksDBStateStoreProvider",
    )
    queries = start(spark, settings, args.starting_offsets)
    log.info("Started %s", ", ".join(q.name for q in queries))
    spark.streams.awaitAnyTermination()
    return 0


if __name__ == "__main__":
    sys.exit(main())
