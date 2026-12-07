"""Schemas and table names shared across jobs.

Why: bronze keeps GTFS exactly as published (all strings) so nothing is lost if the feed
changes; typing happens once, in silver. Listing the files here documents what we ingest and
lets tests check the contract without the 90 MB zip.
"""

from __future__ import annotations

from pyspark.sql.types import (
    DoubleType,
    IntegerType,
    LongType,
    StringType,
    StructField,
    StructType,
)

# Required GTFS files: the pipeline fails fast if any is missing.
GTFS_REQUIRED_FILES: tuple[str, ...] = (
    "agency",
    "routes",
    "stops",
    "trips",
    "stop_times",
    "shapes",
    "calendar",
)

# Optional files: ingested to bronze when present.
GTFS_OPTIONAL_FILES: tuple[str, ...] = (
    "feed_info",
    "fare_attributes",
    "fare_rules",
    "translations",
    "attributions",
    "calendar_dates",
)

# Primary keys of silver tables (used by MERGE and by data-quality uniqueness checks).
SILVER_KEYS: dict[str, tuple[str, ...]] = {
    "routes": ("route_id",),
    "stops": ("stop_id",),
    "trips": ("trip_id",),
    "calendar": ("service_id",),
    "stop_times": ("trip_id", "stop_sequence"),
    "shapes": ("shape_id", "shape_pt_sequence"),
    "shape_lines": ("shape_id",),
}

# GTFS-Realtime VehiclePosition-like message produced by the simulator (PROJECT_CONTEXT 8).
VEHICLE_POSITION_SCHEMA = StructType(
    [
        StructField("vehicle_id", StringType(), False),
        StructField("trip_id", StringType(), True),
        StructField("route_id", StringType(), True),
        StructField("route_short_name", StringType(), True),
        StructField("direction_id", IntegerType(), True),
        StructField("lat", DoubleType(), False),
        StructField("lon", DoubleType(), False),
        StructField("bearing", DoubleType(), True),
        StructField("speed_kmph", DoubleType(), True),
        StructField("current_stop_sequence", IntegerType(), True),
        StructField("current_status", StringType(), True),
        StructField("occupancy_status", StringType(), True),
        StructField("timestamp", LongType(), False),
    ]
)
