"""Shared constant for tests (a plain module so test files can import it)."""

from pathlib import Path

MINI_GTFS = Path(__file__).resolve().parents[2] / "spark" / "tests" / "fixtures" / "gtfs_mini"
