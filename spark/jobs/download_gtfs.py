"""Download and unpack the BMTC GTFS feed (Vonter/bmtc-gtfs).

Why a separate step: downloading is network I/O, not Spark work, and Airflow should be able to
retry it on its own. It also records the feed version and checksum in a small manifest so the
bronze job can tag every row with `_feed_version` and skip nothing silently.

Usage:
    python -m jobs.download_gtfs                 # download from $GTFS_URL
    python -m jobs.download_gtfs --from-file x.zip
    python -m jobs.download_gtfs --skip-if-exists
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import logging
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from common.config import load_settings
from common.schemas import GTFS_OPTIONAL_FILES, GTFS_REQUIRED_FILES

log = logging.getLogger("download_gtfs")

KNOWN_FILES = {f"{name}.txt" for name in GTFS_REQUIRED_FILES + GTFS_OPTIONAL_FILES}


def sha256_of(path: Path) -> str:
    """Return the hex SHA-256 of a file, streamed so the 90 MB zip never sits in memory."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_feed_version(zf: zipfile.ZipFile, fallback: str) -> str:
    """Read `feed_version` from feed_info.txt, falling back to a checksum prefix."""
    if "feed_info.txt" not in zf.namelist():
        return fallback
    with zf.open("feed_info.txt") as fh:
        rows = list(csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8-sig")))
    version = (rows[0].get("feed_version") or "").strip() if rows else ""
    return version or fallback


def validate_and_extract(zip_path: Path, out_root: Path) -> dict[str, str]:
    """Check required files exist, extract known GTFS files, and return a manifest."""
    checksum = sha256_of(zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
        missing = [f"{n}.txt" for n in GTFS_REQUIRED_FILES if f"{n}.txt" not in names]
        if missing:
            raise ValueError(f"GTFS zip is missing required files: {missing}")

        feed_version = read_feed_version(zf, fallback=checksum[:12])
        target = out_root / "extracted" / feed_version
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)

        # Only extract known flat file names: this also rules out zip path traversal.
        for name in sorted(names & KNOWN_FILES):
            with zf.open(name) as src, (target / name).open("wb") as dst:
                shutil.copyfileobj(src, dst)

    return {
        "feed_version": feed_version,
        "sha256": checksum,
        "zip_path": str(zip_path),
        "extracted_path": str(target),
        "downloaded_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def download(url: str, dest: Path) -> None:
    """Download `url` to `dest` atomically (temp file, then rename)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False, suffix=".part") as tmp:
        tmp_path = Path(tmp.name)
        log.info("Downloading %s", url)
        with urllib.request.urlopen(url, timeout=120) as resp:  # noqa: S310 - URL from config
            shutil.copyfileobj(resp, tmp)
    tmp_path.replace(dest)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = load_settings()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=settings.gtfs_url)
    parser.add_argument("--zip-path", default=settings.gtfs_zip_path)
    parser.add_argument("--from-file", help="Use a local GTFS zip instead of downloading")
    parser.add_argument("--skip-if-exists", action="store_true")
    args = parser.parse_args(argv)

    zip_path = Path(args.zip_path)
    if args.from_file:
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        if Path(args.from_file).resolve() != zip_path.resolve():
            shutil.copyfile(args.from_file, zip_path)
    elif not (args.skip_if_exists and zip_path.exists()):
        download(args.url, zip_path)
    else:
        log.info("Using existing %s", zip_path)

    manifest = validate_and_extract(zip_path, zip_path.parent)
    (zip_path.parent / "latest.json").write_text(json.dumps(manifest, indent=2))
    log.info("GTFS feed %s ready at %s", manifest["feed_version"], manifest["extracted_path"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
