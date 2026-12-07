"""GTFS zip validation and extraction (no network)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from jobs import download_gtfs


def _make_zip(
    src_dir: Path, dest: Path, skip: set[str] | None = None, extra: dict[str, str] | None = None
) -> Path:
    with zipfile.ZipFile(dest, "w") as zf:
        for f in src_dir.glob("*.txt"):
            if skip and f.name in skip:
                continue
            zf.write(f, f.name)
        for name, body in (extra or {}).items():
            zf.writestr(name, body)
    return dest


def test_extract_reads_feed_version(gtfs_mini_dir: Path, tmp_path: Path) -> None:
    z = _make_zip(gtfs_mini_dir, tmp_path / "feed.zip", extra={"../evil.txt": "x"})
    manifest = download_gtfs.validate_and_extract(z, tmp_path)
    assert manifest["feed_version"] == "test-v1"
    out = Path(manifest["extracted_path"])
    assert (out / "stop_times.txt").exists()
    assert not (tmp_path / "evil.txt").exists()
    assert len(manifest["sha256"]) == 64


def test_missing_required_file_fails(gtfs_mini_dir: Path, tmp_path: Path) -> None:
    z = _make_zip(gtfs_mini_dir, tmp_path / "feed.zip", skip={"stop_times.txt"})
    with pytest.raises(ValueError, match=r"stop_times\.txt"):
        download_gtfs.validate_and_extract(z, tmp_path)


def test_feed_version_falls_back_to_checksum(gtfs_mini_dir: Path, tmp_path: Path) -> None:
    z = _make_zip(gtfs_mini_dir, tmp_path / "feed.zip", skip={"feed_info.txt"})
    manifest = download_gtfs.validate_and_extract(z, tmp_path)
    assert manifest["feed_version"] == manifest["sha256"][:12]


def test_main_from_file_writes_manifest(gtfs_mini_dir: Path, tmp_path: Path) -> None:
    src = _make_zip(gtfs_mini_dir, tmp_path / "src.zip")
    target = tmp_path / "gtfs" / "bmtc.zip"
    assert download_gtfs.main(["--from-file", str(src), "--zip-path", str(target)]) == 0
    manifest = json.loads((target.parent / "latest.json").read_text())
    assert manifest["feed_version"] == "test-v1"
