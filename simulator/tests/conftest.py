"""Fixtures for simulator tests: the hand-made mini GTFS feed and a deterministic model."""

from __future__ import annotations

import pytest

from simulator.delay_model import DelayModel, DelayParams
from simulator.gtfs_loader import Network, load_network

from tests_sim_paths import MINI_GTFS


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


@pytest.fixture(scope="session")
def mini_network() -> Network:
    return load_network(MINI_GTFS)
