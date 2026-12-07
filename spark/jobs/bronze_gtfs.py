"""Bronze: land every GTFS file as-is in Delta.

Why: bronze is the replayable record of what the source published. All columns stay strings
(no casting, no filtering), and each row carries `_feed_version` and `_ingested_at`, so silver
can always be rebuilt from bronze if a parsing rule changes. Each table is partitioned by
`_feed_version`, and a re-run replaces just that partition, so it never duplicates rows.

Usage:
    python -m jobs.bronze_gtfs [--manifest data/gtfs/latest.json]
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from common.config import Settings, load_settings
from common.delta_io import replace_partition
from common.schemas import GTFS_OPTIONAL_FILES, GTFS_REQUIRED_FILES
from common.spark_session import get_spark

log = logging.getLogger("bronze_gtfs")


def read_gtfs_file(spark: SparkSession, path: Path) -> DataFrame:
    """Read one GTFS CSV with every column as a string (bronze keeps raw values)."""
    return (
        spark.read.option("header", "true")
        .option("inferSchema", "false")
        .option("encoding", "UTF-8")
        .option("multiLine", "false")
        .option("mode", "PERMISSIVE")
        .csv(str(path))
    )


def add_bronze_metadata(df: DataFrame, feed_version: str, source_file: str) -> DataFrame:
    """Attach lineage columns used by every downstream layer."""
    return (
        df.withColumn("_feed_version", F.lit(feed_version))
        .withColumn("_source_file", F.lit(source_file))
        .withColumn("_ingested_at", F.current_timestamp())
    )


def run(
    spark: SparkSession, settings: Settings, extracted: Path, feed_version: str
) -> dict[str, int]:
    """Ingest all known GTFS files from `extracted` and return row counts per table."""
    counts: dict[str, int] = {}
    for name in GTFS_REQUIRED_FILES + GTFS_OPTIONAL_FILES:
        src = extracted / f"{name}.txt"
        if not src.exists():
            if name in GTFS_REQUIRED_FILES:
                raise FileNotFoundError(src)
            log.info("Optional file %s not in feed, skipping", src.name)
            continue
        df = add_bronze_metadata(read_gtfs_file(spark, src), feed_version, src.name)
        target = settings.table_path("bronze", f"gtfs_{name}")
        replace_partition(df, target, "_feed_version", feed_version)
        counts[name] = (
            spark.read.format("delta")
            .load(target)
            .where(F.col("_feed_version") == feed_version)
            .count()
        )
        log.info("bronze.gtfs_%s <- %s rows (feed %s)", name, counts[name], feed_version)
    return counts


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = load_settings()
    parser = argparse.ArgumentParser(description="Load GTFS into bronze Delta tables")
    parser.add_argument(
        "--manifest", default=str(Path(settings.gtfs_zip_path).parent / "latest.json")
    )
    args = parser.parse_args(argv)

    manifest = json.loads(Path(args.manifest).read_text())
    spark = get_spark("bronze_gtfs", settings)
    try:
        run(spark, settings, Path(manifest["extracted_path"]), manifest["feed_version"])
    finally:
        spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
