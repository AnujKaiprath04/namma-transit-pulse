"""Delay model: peaks, hotspots, rain, determinism."""

from __future__ import annotations

import pytest

from simulator.delay_model import (
    NIGHT_FACTOR,
    OFF_PEAK_FACTOR,
    PEAK_FACTOR,
    DelayModel,
    find_hotspot,
    hotspot_factor,
    is_peak,
    peak_factor,
)

H = 3600


def test_peak_factor_shape() -> None:
    assert peak_factor(3 * H) == NIGHT_FACTOR
    assert peak_factor(13 * H) == OFF_PEAK_FACTOR
    assert peak_factor(9 * H + 15 * 60) == pytest.approx(PEAK_FACTOR)
    assert peak_factor(18 * H + 30 * 60) == pytest.approx(PEAK_FACTOR)
    # 15 minutes into the 30-minute ramp: halfway between off-peak and peak.
    assert peak_factor(8 * H + 15 * 60) == pytest.approx((OFF_PEAK_FACTOR + PEAK_FACTOR) / 2)
    assert peak_factor(24 * H + 3 * H) == NIGHT_FACTOR  # after-midnight service times wrap
    assert is_peak(9 * H) and not is_peak(13 * H)


def test_hotspots() -> None:
    assert find_hotspot(12.9177, 77.6238) == "Silk Board"
    assert hotspot_factor(12.9177, 77.6238) > 1.5
    assert hotspot_factor(12.9500, 77.5000) == 1.0  # nowhere special
    assert find_hotspot(12.95, 77.50) is None


def test_rain_is_capped() -> None:
    m = DelayModel()
    assert m.rain_factor(0) == 1.0
    assert m.rain_factor(10) == pytest.approx(1.3)
    assert m.rain_factor(500) == m.rain_factor(20)
    assert m.rain_factor(-5) == 1.0


def test_slowdown_combines_and_clips() -> None:
    m = DelayModel(seed=3)
    calm = [m.slowdown(13 * H, 12.95, 77.50) for _ in range(200)]
    jam = [m.slowdown(9 * H, 12.9177, 77.6238, rain_mm_per_h=20) for _ in range(200)]
    assert sum(jam) / len(jam) > 2 * sum(calm) / len(calm)
    assert all(m.params.min_factor <= f <= m.params.max_factor for f in calm + jam)


def test_same_seed_same_sequence() -> None:
    a, b = DelayModel(seed=7), DelayModel(seed=7)
    assert [a.slowdown(9 * H, 12.97, 77.59) for _ in range(5)] == [
        b.slowdown(9 * H, 12.97, 77.59) for _ in range(5)
    ]


def test_breakdowns_are_rare_and_within_bounds() -> None:
    m = DelayModel(seed=11)
    durations = [d for _ in range(36_000) if (d := m.breakdown_duration_s(10.0)) is not None]
    # 36,000 ticks of 10 s = 100 bus-hours at 1 % per hour: expect about 1, allow 0-6.
    assert len(durations) <= 6
    assert all(300 <= d <= 1200 for d in durations)
