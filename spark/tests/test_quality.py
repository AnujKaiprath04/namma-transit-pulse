"""Data-quality suites: severities, foreign-key checks and the recency window."""

from __future__ import annotations

import dataclasses
from datetime import date
from pathlib import Path

import great_expectations as gx
import pytest
from pyspark.sql import SparkSession
from quality.suites import SILVER, SUITES, TableSuite, suites_for

from common.config import Settings
from jobs.quality_checks import Validator, prepare, run


def _suite(name: str) -> TableSuite:
    return next(s for s in SILVER if s.name == name)


@pytest.fixture()
def lake(settings: Settings, tmp_path: Path) -> Settings:
    """A private lake per test, so these tables never clash with the pipeline tests."""
    return dataclasses.replace(settings, lake_root=str(tmp_path / "lake"))


def _write(
    spark: SparkSession,
    s: Settings,
    layer: str,
    table: str,
    rows: list[tuple[object, ...]],
    schema: str,
) -> None:
    spark.createDataFrame(rows, schema).write.format("delta").mode("overwrite").save(
        s.table_path(layer, table)
    )


def test_suites_for_filters_and_rejects_unknown() -> None:
    assert [s.name for s in suites_for(["gold"], ["gold.route_summary"])] == ["gold.route_summary"]
    assert len(suites_for(["silver", "gold"])) == len(SUITES["silver"]) + len(SUITES["gold"])
    with pytest.raises(ValueError, match=r"silver\.nope"):
        suites_for(["silver"], ["silver.nope"])


def test_critical_and_warning_failures_are_counted_apart(
    spark: SparkSession, lake: Settings
) -> None:
    # A duplicate stop_id is critical; missing Kannada names on 2 of 3 stops is only a warning.
    _write(
        spark,
        lake,
        "silver",
        "stops",
        [
            ("S1", "Majestic", None, 12.97, 77.57),
            ("S1", "Majestic again", None, 12.97, 77.57),
            ("S2", "Silk Board", "ಸಿಲ್ಕ್ ಬೋರ್ಡ್", 12.91, 77.62),
        ],
        "stop_id string, stop_name string, stop_name_kn string, stop_lat double, stop_lon double",
    )
    [summary] = run(spark, lake, [_suite("silver.stops")], dsn=None)

    assert summary["success"] is False
    failed = {(c["expectation"], c["severity"]) for c in summary["checks"] if not c["success"]}
    assert ("expect_column_values_to_be_unique", "critical") in failed
    assert ("expect_column_values_to_not_be_null", "warning") in failed
    assert summary["failed_warning"] == 1
    assert summary["rows"] == 3
    unique = next(
        c for c in summary["checks"] if c["expectation"] == "expect_column_values_to_be_unique"
    )
    assert unique["column"] == "stop_id" and unique["unexpected_count"] == 2


def test_orphan_trips_fail_the_foreign_key_check(spark: SparkSession, lake: Settings) -> None:
    _write(spark, lake, "silver", "routes", [("R1",)], "route_id string")
    _write(spark, lake, "silver", "calendar", [("WK",)], "service_id string")
    _write(
        spark,
        lake,
        "silver",
        "trips",
        [("T1", "R1", "WK", 0, "SH1"), ("T2", "R404", "WK", 1, "SH2")],
        "trip_id string, route_id string, service_id string, direction_id int, shape_id string",
    )
    [summary] = run(spark, lake, [_suite("silver.trips")], dsn=None)

    orphans = [c for c in summary["checks"] if c["expectation"] == "unexpected_rows_expectation"]
    by_desc = {c["description"]: c for c in orphans}
    assert by_desc["every trips.route_id exists in silver.routes"]["success"] is False
    assert by_desc["every trips.route_id exists in silver.routes"]["observed"] == 1
    assert by_desc["every trips.service_id exists in silver.calendar"]["success"] is True
    assert summary["success"] is False


def test_missing_tables_are_skipped(spark: SparkSession, lake: Settings) -> None:
    assert run(spark, lake, [_suite("silver.shapes")], dsn=None) == []


def test_recent_days_window_is_relative_to_newest_partition(spark: SparkSession) -> None:
    df = spark.createDataFrame(
        [(date(2026, 12, 1), False), (date(2026, 12, 9), True), (date(2026, 12, 10), False)],
        "event_date date, off_route boolean",
    )
    out = prepare(df, _suite("silver.vehicle_positions"))
    assert sorted(r.event_date.day for r in out.collect()) == [9, 10]
    assert sorted(r.off_route_int for r in out.collect()) == [0, 1]


def test_every_suite_builds_a_gx_suite() -> None:
    # Catches typos in expectation arguments without touching Spark.
    v = Validator()
    for suites in SUITES.values():
        for s in suites:
            gx_suite = v.context.suites.add_or_update(
                gx.ExpectationSuite(name=s.name, expectations=[e.copy() for e in s.expectations])
            )
            assert len(gx_suite.expectations) == len(s.expectations)
