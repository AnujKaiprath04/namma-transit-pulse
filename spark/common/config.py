"""Runtime configuration read from the environment.

Why: every job runs in three places (laptop venv, Docker Compose, AWS EC2). Reading one
`Settings` object from env vars keeps the jobs identical everywhere and keeps secrets out of
code, as the project's non-negotiables require.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    """Paths and endpoints shared by all Spark jobs."""

    lake_root: str
    s3_endpoint: str | None
    s3_access_key: str | None
    s3_secret_key: str | None
    gtfs_url: str
    gtfs_zip_path: str
    driver_memory: str
    shuffle_partitions: int
    # AWS region of the lake bucket; S3A signs requests for us-east-1 unless told otherwise.
    s3_region: str | None = None

    def table_path(self, layer: str, name: str) -> str:
        """Return the storage path of a Delta table, e.g. ``s3a://lakehouse/silver/stops``."""
        return f"{self.lake_root.rstrip('/')}/{layer}/{name}"


def load_settings() -> Settings:
    """Build `Settings` from environment variables with local-friendly defaults."""
    endpoint = os.getenv("S3_ENDPOINT") or None
    return Settings(
        lake_root=os.getenv("LAKE_ROOT", "data/lake"),
        s3_endpoint=endpoint,
        # Static keys are only used with a custom endpoint (MinIO). Deliberately not
        # AWS_ACCESS_KEY_ID: real AWS keys in a developer's shell must never reach MinIO,
        # and on AWS the instance role is used instead (see spark_session.py).
        s3_access_key=os.getenv("S3_ACCESS_KEY") or os.getenv("MINIO_ROOT_USER"),
        s3_secret_key=os.getenv("S3_SECRET_KEY") or os.getenv("MINIO_ROOT_PASSWORD"),
        gtfs_url=os.getenv(
            "GTFS_URL",
            "https://github.com/Vonter/bmtc-gtfs/raw/refs/heads/main/gtfs/bmtc.zip",
        ),
        gtfs_zip_path=os.getenv("GTFS_ZIP_PATH", "data/gtfs/bmtc.zip"),
        driver_memory=os.getenv("SPARK_DRIVER_MEMORY", "3g"),
        shuffle_partitions=int(os.getenv("SPARK_SHUFFLE_PARTITIONS", "16")),
        s3_region=os.getenv("S3_REGION") or None,
    )
