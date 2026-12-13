"""Run the Great Expectations suites against the lake and log the results.

Why a Spark job and not a GX checkpoint with a stored project: the tables are Delta on
MinIO/S3, which Spark already reads with the right credentials, and the results belong next
to every other job run in ``serving.pipeline_runs`` so the Pipeline page and the API can show
them without a GX Data Docs site.

Each suite becomes one ``quality.<layer>.<table>`` row: status ``failed`` if any critical
expectation failed (warnings never fail a suite), with a per-expectation summary in
``details``. The process exits 1 when a critical expectation fails, so the Airflow task fails
and the export that follows it never ships bad data to the API.

Usage:
    python -m jobs.quality_checks                       # silver and gold
    python -m jobs.quality_checks --layer silver
    python -m jobs.quality_checks --table silver.stops --no-record
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import UTC, datetime
from typing import Any

# Before importing GX: no usage analytics calls from a data pipeline.
os.environ.setdefault("GX_ANALYTICS_ENABLED", "false")

import great_expectations as gx
import psycopg
from great_expectations.core import ExpectationSuiteValidationResult
from great_expectations.core.batch_definition import BatchDefinition
from great_expectations.data_context.types.base import ProgressBarsConfig
from psycopg.types.json import Jsonb
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from quality.suites import SUITES, TableSuite, suites_for

from common.config import Settings, load_settings
from common.delta_io import table_exists
from common.serving import dsn_from_env
from common.spark_session import get_spark

log = logging.getLogger("quality_checks")

MAX_SAMPLE = 5


def _jsonable(v: Any) -> Any:
    """GX observed values can be numpy scalars, dates or nested lists."""
    if v is None or isinstance(v, bool | int | float | str):
        return v
    if isinstance(v, list | tuple):
        return [_jsonable(x) for x in v[:MAX_SAMPLE]]
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    item = getattr(v, "item", None)  # numpy scalar
    return item() if callable(item) else str(v)


def summarize(
    suite: TableSuite, result: ExpectationSuiteValidationResult, rows: int
) -> dict[str, Any]:
    """Compact, JSON-safe summary of one validation run for ``pipeline_runs.details``."""
    checks: list[dict[str, Any]] = []
    for r in result.results:
        cfg = r.expectation_config
        if cfg is None:  # pragma: no cover - GX always sets it for suite runs
            continue
        kw = cfg.kwargs
        severity = getattr(cfg.severity, "value", str(cfg.severity))
        res = r.result or {}
        exc = (r.exception_info or {}).get("exception_message") if not r.success else None
        checks.append(
            {
                "expectation": cfg.type,
                "column": kw.get("column")
                or kw.get("column_list")
                or [c for c in (kw.get("column_A"), kw.get("column_B")) if c]
                or None,
                "description": cfg.description,
                "severity": severity,
                "success": bool(r.success),
                "observed": _jsonable(res.get("observed_value")),
                "unexpected_count": _jsonable(res.get("unexpected_count")),
                "unexpected_percent": _jsonable(res.get("unexpected_percent")),
                "sample": _jsonable(res.get("partial_unexpected_list")) or None,
                "error": exc,
            }
        )
    failed = [c for c in checks if not c["success"]]
    critical = [c for c in failed if c["severity"] == "critical"]
    return {
        "suite": suite.name,
        "rows": rows,
        "evaluated": len(checks),
        "passed": len(checks) - len(failed),
        "failed_critical": len(critical),
        "failed_warning": len(failed) - len(critical),
        "success": not critical,
        "checks": checks,
    }


def prepare(df: DataFrame, suite: TableSuite) -> DataFrame:
    """Apply the suite's recency window and derived columns."""
    if suite.recent_days:
        # Relative to the newest partition, not today: simulated days need not be today.
        newest = df.agg(F.max("event_date")).first()
        if newest and newest[0] is not None:
            df = df.where(
                F.col("event_date") >= F.date_sub(F.lit(newest[0]), suite.recent_days - 1)
            )
    for name, expr in suite.derived.items():
        df = df.withColumn(name, F.expr(expr))
    return df


class Validator:
    """One ephemeral GX context with a Spark datasource; one dataframe asset per suite."""

    def __init__(self) -> None:
        self.context = gx.get_context(mode="ephemeral")
        self.context.variables.progress_bars = ProgressBarsConfig(globally=False)
        self.source = self.context.data_sources.add_spark("lake")
        self._batches: dict[str, BatchDefinition[Any]] = {}

    def validate(self, suite: TableSuite, df: DataFrame) -> ExpectationSuiteValidationResult:
        if suite.name not in self._batches:
            asset = self.source.add_dataframe_asset(suite.name)
            self._batches[suite.name] = asset.add_batch_definition_whole_dataframe("whole")
        gx_suite = self.context.suites.add_or_update(
            gx.ExpectationSuite(
                name=suite.name, expectations=[e.copy() for e in suite.expectations]
            )
        )
        batch = self._batches[suite.name].get_batch(batch_parameters={"dataframe": df})
        return batch.validate(gx_suite, result_format="SUMMARY")


def run_suite(
    spark: SparkSession, settings: Settings, suite: TableSuite, validator: Validator
) -> dict[str, Any] | None:
    """Validate one table. Returns None when the table does not exist yet."""
    path = settings.table_path(suite.layer, suite.table)
    if not table_exists(spark, path):
        log.info("%s not built yet; skipping its suite", suite.name)
        return None
    for layer, table in suite.references:
        spark.read.format("delta").load(settings.table_path(layer, table)).createOrReplaceTempView(
            f"ref_{layer}_{table}"
        )
    df = prepare(spark.read.format("delta").load(path), suite).cache()
    try:
        rows = df.count()
        summary = summarize(suite, validator.validate(suite, df), rows)
    finally:
        df.unpersist()
    for c in summary["checks"]:
        if not c["success"]:
            log.log(
                logging.ERROR if c["severity"] == "critical" else logging.WARNING,
                "%s: %s %s failed (observed=%s unexpected=%s)",
                suite.name,
                c["expectation"],
                c["column"] or "",
                c["observed"],
                c["unexpected_count"],
            )
    log.info(
        "%s: %d/%d passed (%d critical, %d warning failures) on %d rows",
        suite.name,
        summary["passed"],
        summary["evaluated"],
        summary["failed_critical"],
        summary["failed_warning"],
        rows,
    )
    return summary


def record(dsn: str, summary: dict[str, Any], started: datetime) -> None:
    """One pipeline_runs row per suite; the Pipeline page reads ``quality.*`` rows."""
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO serving.pipeline_runs"
            " (job_name, status, started_at, finished_at, rows_written, details)"
            " VALUES (%s, %s, %s, now(), %s, %s)",
            (
                f"quality.{summary['suite']}",
                "success" if summary["success"] else "failed",
                started,
                summary["rows"],
                Jsonb(summary),
            ),
        )


def run(
    spark: SparkSession,
    settings: Settings,
    suites: list[TableSuite],
    dsn: str | None,
) -> list[dict[str, Any]]:
    validator = Validator()
    summaries = []
    for suite in suites:
        started = datetime.now(UTC)
        summary = run_suite(spark, settings, suite, validator)
        if summary is None:
            continue
        summaries.append(summary)
        if dsn:
            record(dsn, summary, started)
    return summaries


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("great_expectations").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description="Run data-quality suites on the lake")
    parser.add_argument("--layer", nargs="+", choices=sorted(SUITES), default=["silver", "gold"])
    parser.add_argument("--table", action="append", default=[], help="e.g. silver.stops")
    parser.add_argument("--no-record", action="store_true", help="Do not write pipeline_runs")
    parser.add_argument(
        "--warn-only", action="store_true", help="Exit 0 even if a critical check fails"
    )
    args = parser.parse_args(argv)

    suites = suites_for(args.layer, args.table)
    settings = load_settings()
    spark = get_spark("quality_checks", settings)
    try:
        summaries = run(spark, settings, suites, None if args.no_record else dsn_from_env())
    finally:
        spark.stop()

    failed = [s["suite"] for s in summaries if not s["success"]]
    if failed:
        log.error("critical expectations failed in: %s", ", ".join(failed))
        return 0 if args.warn_only else 1
    log.info("all %d suites passed their critical expectations", len(summaries))
    return 0


if __name__ == "__main__":
    sys.exit(main())
