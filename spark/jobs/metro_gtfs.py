"""Namma Metro: land the metro GTFS, build stations and lines, and measure bus access per station.

Why: a metro ride starts and ends somewhere else. For most riders in Bengaluru that first and
last mile is a bus, so the question is: which stations have buses at the door, and which are
islands? This joins the unofficial BMRCL GTFS to the BMTC network already in the lakehouse.

Tables:
- ``bronze.metro_<file>``: every metro GTFS file as strings, partitioned by ``_feed_version``
  (a re-run replaces that partition, like the bus bronze).
- ``silver.metro_stations``: one row per station: names (EN + KN), position, lines, weekday
  trains, morning-peak trains per hour, first and last train, entrances (GeoJSON points).
- ``silver.metro_lines``: one row per line: names, colour, weekday trips, stations, length,
  geometry (the longest weekday shape).
- ``gold.metro_station_access``: per station: nearest served bus stop from any entrance, bus
  stops, routes, metro-feeder (MF) routes and weekday / peak bus departures within 400 m, and
  a rank (1 = fewest peak buses an hour, the weakest bus link).

Usage: python -m jobs.metro_gtfs [--from-file bmrcl.zip]
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import urllib.request

import pandas as pd
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql import types as T

from common.config import Settings, load_settings
from common.delta_io import overwrite_table, replace_partition, table_exists
from common.metro import (
    DEFAULT_METRO_URL,
    INTERCHANGE_RADIUS_M,
    PEAK_HOURS,
    Feed,
    feed_version,
    lines,
    read_feed,
    station_access,
    stations,
    stations_within,
)
from common.spark_session import get_spark

log = logging.getLogger("metro_gtfs")

STATION_SCHEMA = T.StructType(
    [
        T.StructField("station_id", T.StringType(), False),
        T.StructField("station_name", T.StringType(), False),
        T.StructField("station_name_kn", T.StringType(), True),
        T.StructField("lat", T.DoubleType(), False),
        T.StructField("lon", T.DoubleType(), False),
        T.StructField("lines", T.ArrayType(T.StringType()), False),
        T.StructField("is_interchange", T.BooleanType(), False),
        T.StructField("weekday_trains", T.IntegerType(), False),
        T.StructField("peak_trains_per_hour", T.DoubleType(), False),
        T.StructField("first_train", T.StringType(), True),
        T.StructField("last_train", T.StringType(), True),
        T.StructField("entrances", T.StringType(), False),
    ]
)
LINE_SCHEMA = T.StructType(
    [
        T.StructField("route_id", T.StringType(), False),
        T.StructField("line_name", T.StringType(), False),
        T.StructField("route_long_name", T.StringType(), True),
        T.StructField("color", T.StringType(), True),
        T.StructField("weekday_trips", T.IntegerType(), False),
        T.StructField("stations", T.IntegerType(), False),
        T.StructField("length_km", T.DoubleType(), False),
        T.StructField("coords", T.StringType(), False),
    ]
)
ACCESS_SCHEMA = T.StructType(
    [
        *[f for f in STATION_SCHEMA.fields if f.name != "entrances"],
        T.StructField("nearest_bus_stop_m", T.DoubleType(), True),
        T.StructField("nearest_bus_stop", T.StringType(), True),
        T.StructField("bus_stops_400m", T.IntegerType(), False),
        T.StructField("bus_routes_400m", T.IntegerType(), False),
        T.StructField("feeder_routes_400m", T.IntegerType(), False),
        T.StructField("feeder_routes", T.StringType(), True),
        T.StructField("bus_departures_400m", T.LongType(), False),
        T.StructField("peak_bus_departures_per_hour", T.DoubleType(), False),
        T.StructField("access_rank", T.IntegerType(), False),
    ]
)
ACCESS_COLUMNS = [f.name for f in ACCESS_SCHEMA.fields]


def fetch(url: str, timeout_s: float = 120) -> bytes:
    if not url.startswith("https://"):
        raise ValueError(f"refusing to fetch non-https URL {url!r}")
    req = urllib.request.Request(url, headers={"User-Agent": "namma-transit-pulse/metro"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - https checked
        data: bytes = resp.read()
    return data


def _rows(df: pd.DataFrame, schema: T.StructType) -> list[tuple[object, ...]]:
    """pandas -> tuples in schema order, with NaN turned into None for Spark."""
    cols = [f.name for f in schema.fields]
    clean = df[cols].astype(object).where(df[cols].notna(), None)
    return [tuple(r) for r in clean.itertuples(index=False, name=None)]


def station_frame(st: pd.DataFrame) -> pd.DataFrame:
    out = st.copy()
    out["entrances"] = [
        json.dumps({"type": "MultiPoint", "coordinates": e}, separators=(",", ":"))
        for e in out["entrances"]
    ]
    return out


def line_frame(ln: pd.DataFrame) -> pd.DataFrame:
    out = ln.copy()
    out["coords"] = [json.dumps(c, separators=(",", ":")) for c in out["coords"]]
    return out


def write_bronze(
    spark: SparkSession, settings: Settings, feed: Feed, version: str
) -> dict[str, int]:
    counts = {}
    for name, df in feed.items():
        sdf = (
            spark.createDataFrame(
                df.astype(str),
                T.StructType([T.StructField(c, T.StringType(), True) for c in df.columns]),
            )
            .withColumn("_feed_version", F.lit(version))
            .withColumn("_ingested_at", F.current_timestamp())
        )
        replace_partition(
            sdf, settings.table_path("bronze", f"metro_{name}"), "_feed_version", version
        )
        counts[name] = len(df)
    return counts


def bus_inputs(
    spark: SparkSession,
    st: pd.DataFrame,
    frequency: DataFrame,
    stop_times: DataFrame,
    trips: DataFrame,
    routes: DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Served bus stops (weekday and peak departures) and the routes at the ones near a
    station. Only stops within the radius of some entrance are joined to the 2 M stop times."""
    weekday = frequency.where(F.col("day_type") == "weekday")
    stops = pd.DataFrame(
        weekday.groupBy("stop_id")
        .agg(
            F.first("stop_name", ignorenulls=True).alias("stop_name"),
            F.first("stop_lat", ignorenulls=True).alias("lat"),
            F.first("stop_lon", ignorenulls=True).alias("lon"),
            F.sum("departures").cast("long").alias("weekday_departures"),
            F.sum(F.when(F.col("hour").isin(*PEAK_HOURS), F.col("departures")).otherwise(0))
            .cast("long")
            .alias("peak_departures"),
        )
        .where("weekday_departures > 0 AND lat IS NOT NULL")
        .toPandas()
    )
    near = stops.loc[
        stations_within(st, stops["lat"], stops["lon"], INTERCHANGE_RADIUS_M), ["stop_id"]
    ]
    if near.empty:
        return stops, pd.DataFrame(columns=["stop_id", "route_id", "route_short_name"])
    stop_routes = pd.DataFrame(
        stop_times.select("trip_id", "stop_id")
        .join(F.broadcast(spark.createDataFrame(near)), "stop_id")
        .join(trips.select("trip_id", "route_id"), "trip_id")
        .select("stop_id", "route_id")
        .distinct()
        .join(routes.select("route_id", "route_short_name"), "route_id", "left")
        .toPandas()
    )
    stop_routes["route_short_name"] = stop_routes["route_short_name"].fillna("")
    return stops, stop_routes


def run(spark: SparkSession, settings: Settings, zip_bytes: bytes) -> int:
    feed = read_feed(zip_bytes)
    version = feed_version(feed, zip_bytes)
    counts = write_bronze(spark, settings, feed, version)
    log.info("bronze metro feed %s: %s", version, counts)

    st = stations(feed)
    ln = lines(feed)
    overwrite_table(
        spark.createDataFrame(_rows(station_frame(st), STATION_SCHEMA), STATION_SCHEMA),
        settings.table_path("silver", "metro_stations"),
    )
    overwrite_table(
        spark.createDataFrame(_rows(line_frame(ln), LINE_SCHEMA), LINE_SCHEMA),
        settings.table_path("silver", "metro_lines"),
    )
    log.info("silver: %d metro stations on %d lines", len(st), len(ln))

    def read(layer: str, name: str) -> DataFrame:
        return spark.read.format("delta").load(settings.table_path(layer, name))

    if not table_exists(spark, settings.table_path("gold", "stop_service_frequency")):
        raise RuntimeError("gold.stop_service_frequency is missing: run the GTFS batch first")
    stops, stop_routes = bus_inputs(
        spark,
        st,
        read("gold", "stop_service_frequency"),
        read("silver", "stop_times"),
        read("silver", "trips"),
        read("silver", "routes"),
    )
    access = station_access(st, stops, stop_routes)
    log.info(
        "%d of %d stations have a served bus stop within %.0f m",
        int((access["bus_stops_400m"] > 0).sum()),
        len(access),
        INTERCHANGE_RADIUS_M,
    )
    overwrite_table(
        spark.createDataFrame(_rows(access, ACCESS_SCHEMA), ACCESS_SCHEMA).withColumn(
            "_built_at", F.current_timestamp()
        ),
        settings.table_path("gold", "metro_station_access"),
    )
    n = read("gold", "metro_station_access").count()
    log.info("gold.metro_station_access = %d rows", n)
    return n


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Namma Metro GTFS and bus access per station")
    parser.add_argument("--from-file", help="Use a saved bmrcl.zip instead of downloading it")
    args = parser.parse_args(argv)
    if args.from_file:
        with open(args.from_file, "rb") as f:
            zip_bytes = f.read()
    else:
        zip_bytes = fetch(os.getenv("METRO_GTFS_URL", DEFAULT_METRO_URL))
    settings = load_settings()
    spark = get_spark("metro_gtfs", settings)
    try:
        run(spark, settings, zip_bytes)
    finally:
        spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
