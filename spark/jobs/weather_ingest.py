"""Hourly weather for Bengaluru from Open-Meteo (free, no API key) into the lake.

Why: rain is the biggest everyday cause of slow buses in Bengaluru, so the corridor and
delay marts need it next to the GPS. Open-Meteo returns the last few days of observed
(reanalysis) weather plus a short forecast in one call.

Tables:
- ``bronze.weather_raw``: the raw JSON of each fetch, keyed by the hour it was fetched, so a
  rerun inside the same hour replaces its own row instead of adding one.
- ``silver.weather_hourly``: one row per IST hour, MERGEd on ``ts``. Later fetches overwrite
  earlier ones, so a forecast hour is replaced by the observed value once it has happened
  (``is_forecast`` tells them apart).

Usage: python -m jobs.weather_ingest [--past-days 2] [--from-file response.json]
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import urllib.parse
import urllib.request
from dataclasses import astuple, dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import types as T

from common.config import Settings, load_settings
from common.delta_io import merge_upsert
from common.spark_session import get_spark

log = logging.getLogger("weather_ingest")

IST = ZoneInfo("Asia/Kolkata")
# Majestic / city centre; one point is enough for a city-wide rain signal.
LAT, LON = 12.97, 77.59
API = "https://api.open-meteo.com/v1/forecast"
HOURLY = (
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation",
    "rain",
    "weather_code",
    "wind_speed_10m",
)

HOURLY_SCHEMA = T.StructType(
    [
        T.StructField("ts", T.TimestampType(), False),
        T.StructField("temperature_c", T.DoubleType(), True),
        T.StructField("humidity_pct", T.DoubleType(), True),
        T.StructField("precipitation_mm", T.DoubleType(), True),
        T.StructField("rain_mm", T.DoubleType(), True),
        T.StructField("weather_code", T.IntegerType(), True),
        T.StructField("wind_kmph", T.DoubleType(), True),
        T.StructField("is_forecast", T.BooleanType(), False),
        T.StructField("fetched_at", T.TimestampType(), False),
    ]
)
RAW_SCHEMA = T.StructType(
    [
        T.StructField("fetch_hour", T.TimestampType(), False),
        T.StructField("fetched_at", T.TimestampType(), False),
        T.StructField("source_url", T.StringType(), False),
        T.StructField("payload", T.StringType(), False),
    ]
)


@dataclass(frozen=True)
class HourlyRow:
    ts: datetime
    temperature_c: float | None
    humidity_pct: float | None
    precipitation_mm: float | None
    rain_mm: float | None
    weather_code: int | None
    wind_kmph: float | None
    is_forecast: bool
    fetched_at: datetime


def build_url(past_days: int, forecast_days: int = 1) -> str:
    query = {
        "latitude": LAT,
        "longitude": LON,
        "hourly": ",".join(HOURLY),
        "timezone": "Asia/Kolkata",
        "past_days": past_days,
        "forecast_days": forecast_days,
        "wind_speed_unit": "kmh",
    }
    return f"{API}?{urllib.parse.urlencode(query)}"


def fetch(url: str, timeout_s: float = 20) -> dict[str, Any]:
    if not url.startswith("https://"):
        raise ValueError(f"refusing to fetch non-https URL {url!r}")
    req = urllib.request.Request(url, headers={"User-Agent": "namma-transit-pulse/weather"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - https checked
        data: dict[str, Any] = json.load(resp)
    return data


def _num(values: list[Any], i: int) -> float | None:
    v = values[i] if i < len(values) else None
    return None if v is None else float(v)


def parse_hourly(payload: dict[str, Any], fetched_at: datetime) -> list[HourlyRow]:
    """Turn Open-Meteo's column arrays into rows.

    Times come back as naive IST wall-clock strings because we ask for
    ``timezone=Asia/Kolkata``. They are tagged with the IST zone here: PySpark turns a
    *naive* datetime into an instant using the machine's zone (UTC in containers), which
    would shift every hour by 5h30. ``fetched_at`` must be IST-aware for the same reason.
    """
    if fetched_at.tzinfo is None:
        raise ValueError("fetched_at must be timezone-aware")
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict) or "time" not in hourly:
        raise ValueError("Open-Meteo response has no hourly.time array")
    if payload.get("timezone") not in (None, "Asia/Kolkata"):
        raise ValueError(f"expected Asia/Kolkata times, got {payload.get('timezone')}")
    cols = {k: hourly.get(k) or [] for k in HOURLY}
    rows = []
    for i, t in enumerate(hourly["time"]):
        ts = datetime.fromisoformat(t).replace(tzinfo=IST)
        code = _num(cols["weather_code"], i)
        rows.append(
            HourlyRow(
                ts=ts,
                temperature_c=_num(cols["temperature_2m"], i),
                humidity_pct=_num(cols["relative_humidity_2m"], i),
                precipitation_mm=_num(cols["precipitation"], i),
                rain_mm=_num(cols["rain"], i),
                weather_code=None if code is None else int(code),
                wind_kmph=_num(cols["wind_speed_10m"], i),
                is_forecast=ts > fetched_at,
                fetched_at=fetched_at,
            )
        )
    return rows


def to_frames(
    spark: SparkSession, payload: dict[str, Any], url: str, fetched_at: datetime
) -> tuple[DataFrame, DataFrame]:
    rows = parse_hourly(payload, fetched_at)
    hourly = spark.createDataFrame([astuple(r) for r in rows], HOURLY_SCHEMA)
    fetch_hour = fetched_at.replace(minute=0, second=0, microsecond=0)
    raw = spark.createDataFrame(
        [(fetch_hour, fetched_at, url, json.dumps(payload, separators=(",", ":")))], RAW_SCHEMA
    )
    return raw, hourly


def run(spark: SparkSession, settings: Settings, payload: dict[str, Any], url: str) -> int:
    fetched_at = datetime.now(IST)
    raw, hourly = to_frames(spark, payload, url, fetched_at)
    merge_upsert(
        spark,
        raw,
        settings.table_path("bronze", "weather_raw"),
        ["fetch_hour"],
        delete_missing=False,
    )
    merge_upsert(
        spark, hourly, settings.table_path("silver", "weather_hourly"), ["ts"], delete_missing=False
    )
    n = hourly.count()
    log.info(
        "weather: merged %d hourly rows (fetched %s IST)", n, fetched_at.isoformat(" ", "minutes")
    )
    return n


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Ingest hourly Bengaluru weather from Open-Meteo")
    parser.add_argument("--past-days", type=int, default=2)
    parser.add_argument("--from-file", help="Use a saved API response instead of the network")
    args = parser.parse_args(argv)

    url = build_url(args.past_days)
    if args.from_file:
        with open(args.from_file, encoding="utf-8") as f:
            payload = json.load(f)
        url = f"file://{args.from_file}"
    else:
        payload = fetch(url)

    settings = load_settings()
    spark = get_spark("weather_ingest", settings)
    try:
        run(spark, settings, payload, url)
    finally:
        spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
