"""Ward coverage: how well each BBMP ward is served by bus stops, for its population.

Why: "where are buses scarce for the people who live there?" is the question a transit
planner asks of a stop network, and the GTFS feed alone cannot answer it. Joining stops to
ward boundaries with Census population gives stops and scheduled departures per resident,
plus the share of each ward within a five-minute walk (400 m) of a stop.

Tables (all overwritten each run, so reruns are idempotent):
- ``bronze.wards_raw``: one row per ward feature as downloaded (properties and geometry JSON).
- ``silver.wards``: typed wards: number, name, assembly constituency, 2011 population, area,
  centroid, GeoJSON geometry.
- ``gold.ward_coverage``: per ward: stops, weekday departures, routes, the per-resident and
  per-area rates, walk access share, and a rank (1 = fewest stops per resident).

Honest limits: the population is Census 2011 (the last one published by ward) on the 2010
ward map of 198 wards; Bengaluru has grown since, so per-resident rates are overstated
everywhere, most in the fast-growing edge wards. Walk access uses straight-line distance.

Usage: python -m jobs.ward_coverage [--from-file BBMP_oldWards.geojson]
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import urllib.request
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql import types as T

from common.config import Settings, load_settings
from common.delta_io import overwrite_table, table_exists
from common.spark_session import get_spark
from common.wards import DEFAULT_WARDS_URL, Ward, assign_wards, parse_wards, walk_access_share

log = logging.getLogger("ward_coverage")

IST = ZoneInfo("Asia/Kolkata")
WALK_RADIUS_M = 400.0

RAW_SCHEMA = T.StructType(
    [
        T.StructField("ward_no", T.IntegerType(), False),
        T.StructField("properties", T.StringType(), False),
        T.StructField("geometry", T.StringType(), False),
        T.StructField("source_url", T.StringType(), False),
        T.StructField("ingested_at", T.TimestampType(), False),
    ]
)
WARD_SCHEMA = T.StructType(
    [
        T.StructField("ward_no", T.IntegerType(), False),
        T.StructField("ward_name", T.StringType(), False),
        T.StructField("assembly_constituency", T.StringType(), True),
        T.StructField("population", T.LongType(), False),
        T.StructField("area_sq_km", T.DoubleType(), False),
        T.StructField("centroid_lat", T.DoubleType(), False),
        T.StructField("centroid_lon", T.DoubleType(), False),
        T.StructField("geometry", T.StringType(), False),
    ]
)


def fetch(url: str, timeout_s: float = 60) -> dict[str, Any]:
    if not url.startswith("https://"):
        raise ValueError(f"refusing to fetch non-https URL {url!r}")
    req = urllib.request.Request(url, headers={"User-Agent": "namma-transit-pulse/wards"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - https checked
        data: dict[str, Any] = json.load(resp)
    return data


def raw_rows(collection: dict[str, Any], url: str, at: datetime) -> list[tuple[Any, ...]]:
    return [
        (
            int(f["properties"]["WARD_NO"]),
            json.dumps(f["properties"], separators=(",", ":")),
            json.dumps(f["geometry"], separators=(",", ":")),
            url,
            at,
        )
        for f in collection["features"]
    ]


def ward_rows(wards: list[Ward]) -> list[tuple[Any, ...]]:
    return [
        (
            w.ward_no,
            w.ward_name,
            w.assembly_constituency,
            w.population,
            w.area_sq_km,
            w.centroid_lat,
            w.centroid_lon,
            w.geometry_json(),
        )
        for w in wards
    ]


def coverage_table(
    wards: list[Ward],
    stops: pd.DataFrame,
    departures: pd.DataFrame,
    routes: pd.DataFrame,
) -> pd.DataFrame:
    """Per-ward coverage from served stops (stop_id, lat, lon, ward_no), weekday departures
    per stop (stop_id, weekday_departures) and distinct routes per ward (ward_no,
    routes_serving)."""
    lon = stops["lon"].to_numpy(dtype=float)
    lat = stops["lat"].to_numpy(dtype=float)
    per_stop = stops.merge(departures, on="stop_id", how="left").fillna({"weekday_departures": 0})
    agg = (
        per_stop[per_stop["ward_no"] >= 0]
        .groupby("ward_no")
        .agg(stops=("stop_id", "size"), weekday_departures=("weekday_departures", "sum"))
    )
    rows = []
    for w in wards:
        n_stops = int(agg["stops"].get(w.ward_no, 0))
        deps = int(agg["weekday_departures"].get(w.ward_no, 0))
        pop = max(w.population, 1)
        rows.append(
            {
                "ward_no": w.ward_no,
                "ward_name": w.ward_name,
                "assembly_constituency": w.assembly_constituency,
                "population": w.population,
                "area_sq_km": w.area_sq_km,
                "population_per_sq_km": round(w.population / max(w.area_sq_km, 1e-6), 1),
                "stops": n_stops,
                "weekday_departures": deps,
                "stops_per_10k": round(n_stops / pop * 10_000, 2),
                "departures_per_1k": round(deps / pop * 1_000, 1),
                "stops_per_sq_km": round(n_stops / max(w.area_sq_km, 1e-6), 2),
                "walk_access_pct": round(100 * walk_access_share(w, lon, lat, WALK_RADIUS_M), 1),
                "centroid_lat": w.centroid_lat,
                "centroid_lon": w.centroid_lon,
            }
        )
    out = pd.DataFrame(rows).merge(routes, on="ward_no", how="left")
    out["routes_serving"] = out["routes_serving"].fillna(0).astype("int64")
    # Ties share a rank; 1 = fewest stops per resident (the ward a planner looks at first).
    out["coverage_rank"] = out["stops_per_10k"].rank(method="min").astype("int64")
    return out


GOLD_COLUMNS = [
    "ward_no",
    "ward_name",
    "assembly_constituency",
    "population",
    "area_sq_km",
    "population_per_sq_km",
    "stops",
    "weekday_departures",
    "routes_serving",
    "stops_per_10k",
    "departures_per_1k",
    "stops_per_sq_km",
    "walk_access_pct",
    "coverage_rank",
    "centroid_lat",
    "centroid_lon",
]


def build(
    spark: SparkSession,
    wards: list[Ward],
    stops: DataFrame,
    stop_times: DataFrame,
    trips: DataFrame,
    frequency: DataFrame,
) -> DataFrame:
    """gold.ward_coverage from silver stops, stop_times, trips and gold.stop_service_frequency."""
    departures = (
        frequency.where(F.col("day_type") == "weekday")
        .groupBy("stop_id")
        .agg(F.sum("departures").cast("long").alias("weekday_departures"))
    )
    # Only stops a bus actually calls at on a weekday: the feed also lists parent stations
    # and platform entries with no departures, which would count one bus station many times.
    served = (
        stops.join(departures, "stop_id")
        .where(F.col("weekday_departures") > 0)
        .select(
            "stop_id",
            F.col("stop_lat").alias("lat"),
            F.col("stop_lon").alias("lon"),
            "weekday_departures",
        )
    )
    served = pd.DataFrame(served.toPandas())
    stops_pd = served[["stop_id", "lat", "lon"]].copy()
    stops_pd["ward_no"] = assign_wards(stops_pd["lon"], stops_pd["lat"], wards)
    log.info(
        "%d of %d served stops are inside a BBMP ward",
        int((stops_pd["ward_no"] >= 0).sum()),
        len(stops_pd),
    )
    stop_ward = spark.createDataFrame(
        stops_pd.loc[stops_pd["ward_no"] >= 0, ["stop_id", "ward_no"]].astype({"ward_no": "int32"})
    )
    routes = (
        stop_times.select("trip_id", "stop_id")
        .join(F.broadcast(stop_ward), "stop_id")
        .join(trips.select("trip_id", "route_id"), "trip_id")
        .groupBy("ward_no")
        .agg(F.countDistinct("route_id").alias("routes_serving"))
        .toPandas()
    )
    table = coverage_table(wards, stops_pd, served[["stop_id", "weekday_departures"]], routes)[
        GOLD_COLUMNS
    ]
    return spark.createDataFrame(table).withColumn("_built_at", F.current_timestamp())


def run(spark: SparkSession, settings: Settings, collection: dict[str, Any], url: str) -> int:
    wards = parse_wards(collection)
    log.info("%d wards, %d residents (Census 2011)", len(wards), sum(w.population for w in wards))
    now = datetime.now(IST)
    overwrite_table(
        spark.createDataFrame(raw_rows(collection, url, now), RAW_SCHEMA),
        settings.table_path("bronze", "wards_raw"),
    )
    overwrite_table(
        spark.createDataFrame(ward_rows(wards), WARD_SCHEMA),
        settings.table_path("silver", "wards"),
    )

    def read(layer: str, name: str) -> DataFrame:
        return spark.read.format("delta").load(settings.table_path(layer, name))

    if not table_exists(spark, settings.table_path("gold", "stop_service_frequency")):
        raise RuntimeError("gold.stop_service_frequency is missing: run the GTFS batch first")
    coverage = build(
        spark,
        wards,
        read("silver", "stops"),
        read("silver", "stop_times"),
        read("silver", "trips"),
        read("gold", "stop_service_frequency"),
    )
    path = settings.table_path("gold", "ward_coverage")
    overwrite_table(coverage, path)
    n = read("gold", "ward_coverage").count()
    log.info("gold.ward_coverage = %d rows", n)
    return n


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="BBMP ward boundaries and bus stop coverage")
    parser.add_argument("--from-file", help="Use a saved GeoJSON instead of downloading it")
    args = parser.parse_args(argv)
    url = os.getenv("WARDS_URL", DEFAULT_WARDS_URL)
    if args.from_file:
        with open(args.from_file, encoding="utf-8") as f:
            collection = json.load(f)
        url = f"file://{args.from_file}"
    else:
        collection = fetch(url)
    settings = load_settings()
    spark = get_spark("ward_coverage", settings)
    try:
        run(spark, settings, collection, url)
    finally:
        spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
