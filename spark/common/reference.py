"""Load the static network (silver GTFS) into the in-memory form the live rules use.

Why: map-matching each GPS point needs its trip's shape and stop schedule. These are read once
from silver when the streaming job starts (about 10 s for the full feed) and kept on the
driver, instead of joining 4 M shape points into every micro-batch.
"""

from __future__ import annotations

import logging
from typing import cast

import numpy as np
import pandas as pd
from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from common.config import Settings
from common.live_logic import ReferenceData, ShapeIndex, TripSchedule

log = logging.getLogger(__name__)


def _segments(ids: np.ndarray) -> list[tuple[int, int]]:
    """Start/end offsets of runs of equal ids in a sorted array."""
    if len(ids) == 0:
        return []
    bounds = np.flatnonzero(ids[1:] != ids[:-1]) + 1
    starts = np.concatenate([[0], bounds])
    ends = np.concatenate([bounds, [len(ids)]])
    return list(zip(starts.tolist(), ends.tolist(), strict=True))


def load_reference(spark: SparkSession, settings: Settings) -> ReferenceData:
    """Build `ReferenceData` from silver.shapes, silver.trips and silver.stop_times."""
    spark.conf.set("spark.sql.execution.arrow.pyspark.enabled", "true")

    shapes_pd = cast(
        pd.DataFrame,
        spark.read.format("delta")
        .load(settings.table_path("silver", "shapes"))
        .select("shape_id", "shape_pt_sequence", "lat", "lon", "shape_dist_m")
        .toPandas(),
    ).sort_values(["shape_id", "shape_pt_sequence"], kind="stable")
    sid = shapes_pd["shape_id"].to_numpy()
    lat, lon = shapes_pd["lat"].to_numpy(float), shapes_pd["lon"].to_numpy(float)
    dist = shapes_pd["shape_dist_m"].to_numpy(float)
    shapes = {
        str(sid[a]): ShapeIndex(np.maximum.accumulate(np.nan_to_num(dist[a:b])), lat[a:b], lon[a:b])
        for a, b in _segments(sid)
    }

    st = cast(
        pd.DataFrame,
        spark.read.format("delta")
        .load(settings.table_path("silver", "stop_times"))
        .join(
            spark.read.format("delta")
            .load(settings.table_path("silver", "trips"))
            .select("trip_id", "shape_id"),
            "trip_id",
        )
        .where(F.col("arrival_s").isNotNull() & F.col("shape_dist_m").isNotNull())
        .select("trip_id", "shape_id", "stop_sequence", "arrival_s", "shape_dist_m")
        .toPandas(),
    ).sort_values(["trip_id", "stop_sequence"], kind="stable")
    tid = st["trip_id"].to_numpy()
    shape_of = st["shape_id"].to_numpy()
    arr = st["arrival_s"].to_numpy(float)
    sdist = st["shape_dist_m"].to_numpy(float)
    trips = {
        str(tid[a]): TripSchedule(
            str(shape_of[a]), np.maximum.accumulate(sdist[a:b]), np.maximum.accumulate(arr[a:b])
        )
        for a, b in _segments(tid)
        if b - a >= 2
    }
    log.info("Reference data: %d shapes, %d trips", len(shapes), len(trips))
    return ReferenceData(shapes=shapes, trips=trips)
