"""Fixtures for simulator tests: the hand-made mini GTFS feed and a deterministic model."""

from __future__ import annotations

import pytest

from simulator.gtfs_loader import Network, load_network

from tests_sim_paths import MINI_GTFS, FixedDelayModel  # noqa: F401 - re-exported


@pytest.fixture(scope="session")
def mini_network() -> Network:
    return load_network(MINI_GTFS)
