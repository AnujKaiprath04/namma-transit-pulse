"""Open-Meteo parsing and the idempotent weather merge."""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from pyspark.sql import SparkSession

from common.config import Settings
from jobs.weather_ingest import IST, build_url, parse_hourly, run

FIXTURE = Path(__file__).parent / "fixtures" / "open_meteo_hourly.json"


@pytest.fixture()
def payload() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return data


def test_parse_keeps_ist_wall_time_and_flags_forecast(payload: dict[str, Any]) -> None:
    rows = parse_hourly(payload, fetched_at=datetime(2026, 12, 13, 8, 40, tzinfo=IST))
    assert [r.ts.hour for r in rows] == [7, 8, 9, 10]  # no 5h30 shift
    assert [r.is_forecast for r in rows] == [False, False, True, True]
    assert rows[2].rain_mm == 4.6 and rows[2].weather_code == 63
    assert rows[3].precipitation_mm is None


def test_parse_rejects_utc_or_malformed_payloads(payload: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="Asia/Kolkata"):
        parse_hourly({**payload, "timezone": "GMT"}, datetime(2026, 12, 13, tzinfo=IST))
    with pytest.raises(ValueError, match="aware"):
        parse_hourly(payload, datetime(2026, 12, 13))
    with pytest.raises(ValueError, match="hourly"):
        parse_hourly({"timezone": "Asia/Kolkata"}, datetime(2026, 12, 13, tzinfo=IST))


def test_url_asks_for_ist_and_past_days() -> None:
    url = build_url(past_days=3)
    assert "timezone=Asia%2FKolkata" in url and "past_days=3" in url and "rain" in url


def test_rerun_merges_instead_of_duplicating(
    spark: SparkSession, settings: Settings, tmp_path: Path, payload: dict[str, Any]
) -> None:
    lake = dataclasses.replace(settings, lake_root=str(tmp_path / "lake"))
    run(spark, lake, payload, "file://fixture")
    later = json.loads(json.dumps(payload))
    later["hourly"]["rain"][3] = 0.4  # a forecast hour, now observed
    run(spark, lake, later, "file://fixture")

    hourly = spark.read.format("delta").load(lake.table_path("silver", "weather_hourly"))
    assert hourly.count() == 4
    # Stored as IST wall time in an IST session: 07:00..10:00, not shifted to 12:30..15:30.
    assert sorted(r.h for r in hourly.selectExpr("hour(ts) AS h").collect()) == [7, 8, 9, 10]
    assert hourly.where("hour(ts) = 10").first()["rain_mm"] == 0.4  # type: ignore[index]
    raw = spark.read.format("delta").load(lake.table_path("bronze", "weather_raw"))
    assert raw.count() == 1  # both runs fell in the same fetch hour
