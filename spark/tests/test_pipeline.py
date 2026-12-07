"""End-to-end bronze -> silver -> gold on a tiny hand-made GTFS feed.

The fixture has: one route with two directions (one trip running past midnight), one
weekend-only Vajra route whose timetable implies an impossible 112 km/h, a stop outside the
Bengaluru bbox, a duplicated stop_times row, and Kannada names for two stops.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pyspark.sql import DataFrame, SparkSession

from common.config import Settings
from jobs import bronze_gtfs, gold_network, silver_gtfs

pytestmark = pytest.mark.spark


@pytest.fixture(scope="module")
def built(spark: SparkSession, settings: Settings, gtfs_mini_dir: Path) -> Settings:
    bronze_gtfs.run(spark, settings, gtfs_mini_dir, "test-v1")
    silver_gtfs.run(spark, settings, "test-v1")
    gold_network.run(spark, settings)
    return settings


def load(spark: SparkSession, settings: Settings, layer: str, name: str) -> DataFrame:
    return spark.read.format("delta").load(settings.table_path(layer, name))


def test_bronze_keeps_raw_strings_and_lineage(spark: SparkSession, built: Settings) -> None:
    df = load(spark, built, "bronze", "gtfs_stop_times")
    assert df.count() == 9  # duplicates are kept in bronze
    assert dict(df.dtypes)["arrival_time"] == "string"
    assert {r._feed_version for r in df.select("_feed_version").distinct().collect()} == {"test-v1"}


def test_rerun_is_idempotent(spark: SparkSession, built: Settings, gtfs_mini_dir: Path) -> None:
    bronze_gtfs.run(spark, built, gtfs_mini_dir, "test-v1")
    silver_gtfs.run(spark, built, "test-v1")
    gold_network.run(spark, built)
    assert load(spark, built, "bronze", "gtfs_stop_times").count() == 9
    assert load(spark, built, "silver", "stops").count() == 4
    assert load(spark, built, "silver", "stop_times").count() == 8
    assert load(spark, built, "gold", "route_summary").count() == 2


def test_latest_feed_version(spark: SparkSession, built: Settings) -> None:
    assert silver_gtfs.latest_feed_version(spark, built) == "test-v1"


def test_silver_routes_parse_route_desc(spark: SparkSession, built: Settings) -> None:
    rows = {r.route_id: r for r in load(spark, built, "silver", "routes").collect()}
    assert rows["BMTC:r1"].has_mobile_ticketing is True
    assert rows["BMTC:r1"].service_types == ["Ordinary"]
    assert rows["BMTC:r1"].service_class == "Ordinary"
    assert rows["BMTC:r2"].has_mobile_ticketing is False
    assert rows["BMTC:r2"].service_types == ["Vajra", "Vayu Vajra"]


def test_silver_stops_kannada_and_bbox(spark: SparkSession, built: Settings) -> None:
    rows = {r.stop_id: r for r in load(spark, built, "silver", "stops").collect()}
    assert rows["A"].stop_name_kn == "ನಿಲ್ದಾಣ ಎ"
    assert rows["C"].stop_name_kn is None
    assert rows["A"].in_bengaluru_bbox is True
    assert rows["D"].in_bengaluru_bbox is False


def test_silver_stop_times_after_midnight_and_dedup(spark: SparkSession, built: Settings) -> None:
    df = load(spark, built, "silver", "stop_times")
    assert df.where("trip_id = 'S1:t1'").count() == 3
    last = df.where("trip_id = 'S2:t2' AND stop_sequence = 3").first()
    assert last is not None
    assert last.arrival_s == 24 * 3600 + 10 * 60


def test_silver_shape_lines_sorted_and_measured(spark: SparkSession, built: Settings) -> None:
    rows = {r.shape_id: r for r in load(spark, built, "silver", "shape_lines").collect()}
    assert rows["S1"].n_points == 3
    assert rows["S1"].length_m == pytest.approx(2223.9, abs=1.0)
    # S3 points arrive out of order in shapes.txt; the WKT must still start at sequence 0.
    assert rows["S3"].wkt == "LINESTRING(77.59 12.99, 77.59 13.5)"


def test_gold_trip_stats(spark: SparkSession, built: Settings) -> None:
    rows = {r.trip_id: r for r in load(spark, built, "gold", "trip_stats").collect()}
    t1 = rows["S1:t1"]
    assert (t1.n_stops, t1.duration_s, t1.distance_m) == (3, 1200, 2224.0)
    assert t1.scheduled_speed_kmph == pytest.approx(6.67, abs=0.01)


def test_gold_route_summary(spark: SparkSession, built: Settings) -> None:
    rows = {r.route_id: r for r in load(spark, built, "gold", "route_summary").collect()}
    r1 = rows["BMTC:r1"]
    assert r1.trips_total == 2
    assert r1.trips_per_weekday == 2
    assert r1.avg_trips_per_day == 2.0
    assert r1.n_directions == 2
    assert r1.stops_count == 3
    assert r1.length_km == pytest.approx(2.22, abs=0.01)
    assert (r1.first_departure, r1.last_departure) == ("09:00", "23:50")
    assert r1.avg_scheduled_speed_kmph == pytest.approx(6.67, abs=0.01)

    r2 = rows["BMTC:r2"]
    assert r2.trips_per_weekday == 0  # weekend-only service
    assert r2.avg_trips_per_day == pytest.approx(0.3, abs=0.01)
    assert r2.avg_scheduled_speed_kmph is None  # 112 km/h timetable is filtered out


def test_gold_stop_frequency_wraps_after_midnight(spark: SparkSession, built: Settings) -> None:
    df = load(spark, built, "gold", "stop_service_frequency")
    a_weekday = {
        r.hour: r.departures for r in df.where("stop_id = 'A' AND day_type = 'weekday'").collect()
    }
    assert a_weekday == {9: 1, 0: 1}  # 24:10 departure is counted in hour 0
    c_sat = {
        r.hour: r.departures for r in df.where("stop_id = 'C' AND day_type = 'saturday'").collect()
    }
    assert c_sat == {9: 1, 23: 1, 7: 1}
    a_row = df.where("stop_id = 'A'").first()
    assert a_row is not None and a_row.stop_name_kn == "ನಿಲ್ದಾಣ ಎ"
