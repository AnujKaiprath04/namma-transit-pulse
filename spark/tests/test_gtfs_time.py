"""GTFS time parsing, including after-midnight times (> 24:00:00)."""

from __future__ import annotations

import pytest
from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from common.gtfs_time import format_gtfs_time, gtfs_time_to_seconds, parse_gtfs_time


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("00:00:00", 0),
        ("09:10:00", 33_000),
        ("23:59:59", 86_399),
        ("24:00:00", 86_400),
        ("25:10:05", 90_605),
        (" 7:05:00 ", 25_500),
        ("47:59:59", 172_799),
    ],
)
def test_parse_valid(value: str, expected: int) -> None:
    assert parse_gtfs_time(value) == expected


@pytest.mark.parametrize("value", [None, "", "9:10", "aa:bb:cc", "10:60:00", "10:00:61"])
def test_parse_invalid_returns_none(value: str | None) -> None:
    assert parse_gtfs_time(value) is None


def test_format_roundtrip_keeps_hours_past_24() -> None:
    assert format_gtfs_time(90_605) == "25:10:05"
    for s in (0, 33_000, 86_400, 172_799):
        assert parse_gtfs_time(format_gtfs_time(s)) == s


@pytest.mark.spark
def test_spark_expression_matches_python(spark: SparkSession) -> None:
    values = ["00:00:00", "09:10:00", "24:00:00", "25:10:05", " 7:05:00 ", "", "10:60:00", None]
    df = spark.createDataFrame([(v,) for v in values], "t string")
    got = [r.s for r in df.select(gtfs_time_to_seconds(F.col("t")).alias("s")).collect()]
    assert got == [parse_gtfs_time(v) for v in values]
