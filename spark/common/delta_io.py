"""Idempotent Delta write helpers.

Why: the project rule is "re-running a batch must not duplicate data". Each helper below is
safe to call twice with the same input:

* `replace_partition` - bronze: rewrite only the slice for one feed version (replaceWhere).
* `merge_upsert`      - silver dims: Delta MERGE on business keys, deleting rows that vanished
                        from the new feed so silver always mirrors the latest GTFS.
* `overwrite_table`   - large silver facts and gold marts: full, atomic snapshot rewrite. For
                        2M+ row tables that are fully recomputed each run, an atomic overwrite
                        is cheaper than MERGE and equally idempotent (Delta keeps history).
"""

from __future__ import annotations

from collections.abc import Sequence

from delta.tables import DeltaTable
from pyspark.sql import DataFrame, SparkSession


def table_exists(spark: SparkSession, path: str) -> bool:
    """Return True if a Delta table exists at `path`."""
    return bool(DeltaTable.isDeltaTable(spark, path))


def replace_partition(df: DataFrame, path: str, partition_col: str, partition_value: str) -> None:
    """Overwrite exactly one partition value, creating the table if needed."""
    safe_value = partition_value.replace("'", "''")
    (
        df.write.format("delta")
        .mode("overwrite")
        .partitionBy(partition_col)
        .option("replaceWhere", f"{partition_col} = '{safe_value}'")
        .option("mergeSchema", "true")
        .save(path)
    )


def overwrite_table(df: DataFrame, path: str, partition_by: Sequence[str] = ()) -> None:
    """Atomically replace the whole table (schema changes allowed)."""
    writer = df.write.format("delta").mode("overwrite").option("overwriteSchema", "true")
    if partition_by:
        writer = writer.partitionBy(*partition_by)
    writer.save(path)


def merge_upsert(
    spark: SparkSession,
    df: DataFrame,
    path: str,
    keys: Sequence[str],
    delete_missing: bool = True,
) -> None:
    """MERGE `df` into the Delta table at `path` on `keys` (create on first run)."""
    if not table_exists(spark, path):
        overwrite_table(df, path)
        return

    condition = " AND ".join(f"t.`{k}` = s.`{k}`" for k in keys)
    merge = (
        DeltaTable.forPath(spark, path)
        .alias("t")
        .merge(df.alias("s"), condition)
        .whenMatchedUpdateAll()
        .whenNotMatchedInsertAll()
    )
    if delete_missing:
        merge = merge.whenNotMatchedBySourceDelete()
    merge.execute()
