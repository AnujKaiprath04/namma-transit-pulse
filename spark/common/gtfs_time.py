"""GTFS time handling.

Why: GTFS times are "service day" clock strings that can run past midnight (``25:10:00``
means 01:10 the next calendar day, but still the same trip and service day). Parsing them as
timestamps silently breaks after-midnight trips, so we store seconds since service-day start.
"""

from __future__ import annotations

from pyspark.sql import Column
from pyspark.sql import functions as F

SECONDS_PER_DAY = 86_400


def parse_gtfs_time(value: str | None) -> int | None:
    """Convert ``HH:MM:SS`` (HH may be >= 24) to seconds since service-day start.

    Returns ``None`` for empty or malformed input instead of raising, because a single bad
    row in a 2-million-row file should be quarantined, not crash the batch.
    """
    if value is None:
        return None
    parts = value.strip().split(":")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    h, m, s = (int(p) for p in parts)
    if m >= 60 or s >= 60:
        return None
    return h * 3600 + m * 60 + s


def format_gtfs_time(seconds: int) -> str:
    """Inverse of `parse_gtfs_time`; keeps hours above 24 (``90000`` -> ``25:00:00``)."""
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def gtfs_time_to_seconds(col: Column) -> Column:
    """Spark expression equivalent of `parse_gtfs_time` (no Python UDF, so it stays fast)."""
    trimmed = F.trim(col)
    valid = trimmed.rlike(r"^\d{1,3}:[0-5]\d:[0-5]\d$")
    parts = F.split(trimmed, ":")
    seconds = (
        parts.getItem(0).cast("int") * 3600
        + parts.getItem(1).cast("int") * 60
        + parts.getItem(2).cast("int")
    )
    return F.when(valid, seconds).otherwise(F.lit(None).cast("int"))


def seconds_to_hhmm(col: Column) -> Column:
    """Format seconds-since-service-day as ``HH:MM`` keeping hours >= 24 (for display)."""
    hours = F.floor(col / 3600).cast("int")
    minutes = F.floor((col % 3600) / 60).cast("int")
    return F.format_string("%02d:%02d", hours, minutes)
