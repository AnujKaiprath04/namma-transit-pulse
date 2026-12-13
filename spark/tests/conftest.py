"""Shared pytest fixtures.

Why: starting a Delta-enabled SparkSession costs ~10 s, so one session is shared across the
whole test run, writing to a temporary local "lake" instead of MinIO.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from pyspark.sql import SparkSession

from common.config import Settings
from common.spark_session import get_spark


@pytest.fixture(scope="session")
def settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    lake = tmp_path_factory.mktemp("lake")
    return Settings(
        lake_root=str(lake),
        s3_endpoint=None,
        s3_access_key=None,
        s3_secret_key=None,
        gtfs_url="file:///dev/null",
        gtfs_zip_path=str(lake / "gtfs" / "bmtc.zip"),
        driver_memory="1g",
        shuffle_partitions=2,
    )


@pytest.fixture(scope="session")
def spark(settings: Settings) -> Iterator[SparkSession]:
    # pytest's `pythonpath` setting only reaches this process. Python UDF workers (e.g.
    # applyInPandas) import job modules themselves, so they need spark/ on PYTHONPATH, as
    # the Docker image sets it.
    spark_dir = str(Path(__file__).resolve().parents[1])
    paths = [spark_dir, *filter(None, os.environ.get("PYTHONPATH", "").split(os.pathsep))]
    os.environ["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(paths))
    session = get_spark("tests", settings)
    yield session
    session.stop()


FIXTURES = Path(__file__).parent / "fixtures" / "gtfs_mini"


@pytest.fixture(scope="session")
def gtfs_mini_dir() -> Path:
    return FIXTURES
