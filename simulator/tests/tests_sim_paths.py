"""Shared test helpers (a plain module, not conftest, so test files can import from it).

Every test tree has a conftest.py; importing names from "conftest" would pick whichever tree
pytest loaded first, so shared helpers live in uniquely named modules.
"""

from __future__ import annotations

from pathlib import Path

from simulator.delay_model import DelayModel, DelayParams

MINI_GTFS = Path(__file__).resolve().parents[2] / "spark" / "tests" / "fixtures" / "gtfs_mini"


class FixedDelayModel(DelayModel):
    """Delay model with a constant slowdown and no randomness in movement."""

    def __init__(self, factor: float = 1.0, dwell_s: float = 0.0) -> None:
        super().__init__(seed=1, params=DelayParams(noise_sigma=0.0, breakdown_per_hour=0.0))
        self.factor = factor
        self.dwell_s = dwell_s

    def slowdown(
        self, time_of_day_s: float, lat: float, lon: float, rain_mm_per_h: float = 0.0
    ) -> float:
        return self.factor

    def extra_dwell_s(self, peak: bool) -> float:
        return self.dwell_s
