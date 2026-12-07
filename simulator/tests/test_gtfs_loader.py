"""Loading GTFS into arrays, including after-midnight times and out-of-order shape points."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from simulator.gtfs_loader import (
    Network,
    cumulative_distance_m,
    gtfs_times_to_seconds,
    load_network,
    parse_gtfs_time,
)

from tests_sim_paths import MINI_GTFS


@pytest.mark.parametrize(
    ("value", "expected"),
    [("09:10:00", 33_000), ("24:10:00", 87_000), ("25:00:01", 90_001), ("bad", None), ("", None)],
)
def test_parse_gtfs_time(value: str, expected: int | None) -> None:
    assert parse_gtfs_time(value) == expected


def test_vectorised_times_match_scalar() -> None:
    values = pd.Series(["09:10:00", "24:10:00", "x", "09:10:00", None])
    got = gtfs_times_to_seconds(values)
    assert got[:2].tolist() == [33_000.0, 87_000.0]
    assert np.isnan(got[2]) and np.isnan(got[4])
    assert got[3] == 33_000.0


def test_mini_network_shapes_and_trips(mini_network: Network) -> None:
    assert set(mini_network.trips) == {"S1:t1", "S2:t2", "S3:t3"}
    t2 = mini_network.trips["S2:t2"]
    assert t2.end_s == 24 * 3600 + 600  # after-midnight arrival kept as > 24 h
    assert t2.stop_ids == ("C", "B", "A")
    # S3 points are out of order in shapes.txt; the loader sorts by sequence.
    s3 = mini_network.shapes["S3"]
    assert s3.lat.tolist() == [12.99, 13.5]
    assert s3.length_m == 56_000.0


def test_duplicate_stop_time_rows_do_not_break_monotonic_distance(mini_network: Network) -> None:
    t1 = mini_network.trips["S1:t1"]
    assert np.all(np.diff(t1.stop_dist_m) >= 0)


def test_service_days(mini_network: Network) -> None:
    assert mini_network.runs_on("S1:t1", 2)  # Wednesday
    assert not mini_network.runs_on("S3:t3", 2)
    assert mini_network.runs_on("S3:t3", 5)  # Saturday


def test_route_filter_by_short_name() -> None:
    net = load_network(MINI_GTFS, {"KIA-9"})
    assert set(net.trips) == {"S3:t3"}
    with pytest.raises(ValueError, match="No routes"):
        load_network(MINI_GTFS, {"does-not-exist"})


def test_cumulative_distance() -> None:
    d = cumulative_distance_m(np.array([12.97, 12.98, 12.99]), np.array([77.59, 77.59, 77.59]))
    assert d[0] == 0.0
    assert d[-1] == pytest.approx(2223.9, abs=1.0)
