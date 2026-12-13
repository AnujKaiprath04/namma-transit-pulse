"""Settings must switch cleanly between MinIO (laptop) and real S3 (the EC2 deploy)."""

from __future__ import annotations

import pytest

from common.config import load_settings


def test_minio_settings_use_endpoint_and_minio_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("S3_ENDPOINT", "http://minio:9000")
    monkeypatch.delenv("S3_ACCESS_KEY", raising=False)
    monkeypatch.setenv("MINIO_ROOT_USER", "minio-user")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "must-never-be-used")
    settings = load_settings()
    assert settings.s3_endpoint == "http://minio:9000"
    assert settings.s3_access_key == "minio-user"


def test_empty_endpoint_means_aws_with_region(monkeypatch: pytest.MonkeyPatch) -> None:
    # The Terraform user data writes S3_ENDPOINT= (empty) and S3_REGION=<region>.
    monkeypatch.setenv("S3_ENDPOINT", "")
    monkeypatch.setenv("S3_REGION", "ap-south-1")
    monkeypatch.setenv("LAKE_ROOT", "s3a://ntp-lake-bucket")
    settings = load_settings()
    assert settings.s3_endpoint is None
    assert settings.s3_region == "ap-south-1"
    assert (
        settings.table_path("gold", "route_summary") == "s3a://ntp-lake-bucket/gold/route_summary"
    )


def test_region_defaults_to_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("S3_REGION", raising=False)
    assert load_settings().s3_region is None
