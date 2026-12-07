"""Haversine distance in Python and as a Spark expression."""

from __future__ import annotations

import pytest
from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from common.geo import haversine_m, haversine_m_col, in_bengaluru_bbox


def test_zero_distance() -> None:
    assert haversine_m(12.97, 77.59, 12.97, 77.59) == 0.0


def test_one_hundredth_degree_latitude_is_about_1112_m() -> None:
    assert haversine_m(12.97, 77.59, 12.98, 77.59) == pytest.approx(1111.95, abs=0.5)


def test_majestic_to_silk_board_is_about_10_km() -> None:
    # Kempegowda Bus Station -> Silk Board junction, straight line.
    d = haversine_m(12.9767, 77.5713, 12.9176, 77.6233)
    assert 8_000 < d < 9_000


@pytest.mark.spark
def test_spark_haversine_matches_python(spark: SparkSession) -> None:
    df = spark.createDataFrame(
        [(12.9767, 77.5713, 12.9176, 77.6233)], "a double, b double, c double, d double"
    )
    got = df.select(
        haversine_m_col(F.col("a"), F.col("b"), F.col("c"), F.col("d")).alias("m")
    ).first()
    assert got is not None
    assert got.m == pytest.approx(haversine_m(12.9767, 77.5713, 12.9176, 77.6233), rel=1e-9)


@pytest.mark.spark
def test_bbox(spark: SparkSession) -> None:
    df = spark.createDataFrame(
        [(12.97, 77.59), (13.5, 77.59), (12.97, 78.2)], "lat double, lon double"
    )
    flags = [
        r.ok for r in df.select(in_bengaluru_bbox(F.col("lat"), F.col("lon")).alias("ok")).collect()
    ]
    assert flags == [True, False, False]
