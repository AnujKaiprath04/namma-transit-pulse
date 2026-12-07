"""Geospatial helpers shared by batch jobs, the streaming job and tests.

Why: the project avoids a heavy geo dependency (Sedona) for now. Haversine distance is enough
for bus-scale distances (metres to tens of km) and works both in plain Python (simulator, tests)
and as a native Spark expression (no UDF overhead on millions of shape points).
"""

from __future__ import annotations

import math

from pyspark.sql import Column
from pyspark.sql import functions as F

EARTH_RADIUS_M = 6_371_008.8

# Bengaluru bounding box used for validation (see PROJECT_CONTEXT section 7).
BLR_LAT_MIN, BLR_LAT_MAX = 12.7, 13.3
BLR_LON_MIN, BLR_LON_MAX = 77.3, 77.9


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres between two WGS84 points."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def haversine_m_col(lat1: Column, lon1: Column, lat2: Column, lon2: Column) -> Column:
    """Spark-native haversine distance in metres."""
    p1, p2 = F.radians(lat1), F.radians(lat2)
    dp = p2 - p1
    dl = F.radians(lon2) - F.radians(lon1)
    a = F.pow(F.sin(dp / 2), 2) + F.cos(p1) * F.cos(p2) * F.pow(F.sin(dl / 2), 2)
    return F.lit(2 * EARTH_RADIUS_M) * F.asin(F.sqrt(a))


def in_bengaluru_bbox(lat: Column, lon: Column) -> Column:
    """True when a point falls inside the Bengaluru validation bounding box."""
    return lat.between(BLR_LAT_MIN, BLR_LAT_MAX) & lon.between(BLR_LON_MIN, BLR_LON_MAX)
