"""Kafka record parsing and the fixed GPS column types (batch DataFrames stand in for Kafka)."""

from __future__ import annotations

import json

import pytest
from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from jobs.stream_positions import GPS_COLUMN_TYPES, parse_positions

pytestmark = pytest.mark.spark


def kafka_frame(spark: SparkSession, values: list[str]):  # type: ignore[no-untyped-def]
    rows = [(v.encode(), 0, i) for i, v in enumerate(values)]
    return spark.createDataFrame(rows, "value binary, partition int, offset long")


def msg(vehicle: str, ts: int, **kw: object) -> str:
    base: dict[str, object] = {
        "vehicle_id": vehicle, "trip_id": "T", "route_id": "R", "route_short_name": "1",
        "direction_id": 0, "lat": 12.97, "lon": 77.59, "bearing": 10.0, "speed_kmph": 20.0,
        "current_stop_sequence": 3, "current_status": "IN_TRANSIT_TO",
        "occupancy_status": "FEW_SEATS_AVAILABLE", "timestamp": ts,
    }  # fmt: skip
    base.update(kw)
    return json.dumps(base)


def test_parse_dedupes_and_drops_garbage(spark: SparkSession) -> None:
    raw = kafka_frame(
        spark,
        [
            msg("A", 1_796_613_310),
            msg("A", 1_796_613_310),  # duplicate delivery
            msg("A", 1_796_613_320),
            msg("B", 1_796_613_310),
            "not json",
            json.dumps({"lat": 12.9}),  # no vehicle_id
        ],
    )
    out = parse_positions(raw).orderBy("vehicle_id", "timestamp").collect()
    assert [(r.vehicle_id, r.timestamp) for r in out] == [
        ("A", 1_796_613_310),
        ("A", 1_796_613_320),
        ("B", 1_796_613_310),
    ]
    assert out[0].event_ts is not None and out[0].kafka_partition == 0


def test_gps_column_types_cover_message_schema(spark: SparkSession) -> None:
    raw = kafka_frame(spark, [msg("A", 1_796_613_310)])
    parsed = parse_positions(raw)
    missing = [c for c in parsed.columns if c not in GPS_COLUMN_TYPES]
    assert missing == []
    cast = parsed.select(*[F.col(c).cast(GPS_COLUMN_TYPES[c]).alias(c) for c in parsed.columns])
    assert dict(cast.dtypes)["direction_id"] == "int"
    assert dict(cast.dtypes)["kafka_offset"] == "bigint"


def test_dates_are_ist_service_days(spark: SparkSession) -> None:
    """event_date / ingest_date use the IST calendar day (session time zone), no double shift.

    19:00 IST on 7 Dec is 13:30 UTC; shifting it again with from_utc_timestamp would land on
    00:30 the next day and file evening positions under the wrong partition.
    """
    df = spark.createDataFrame([(1_765_114_200,)], ["epoch"]).select(
        F.col("epoch").cast("timestamp").alias("ts")
    )
    row = df.select(F.to_date("ts").alias("d"), F.hour("ts").alias("h")).first()
    assert row is not None
    assert (str(row["d"]), row["h"]) == ("2025-12-07", 19)
