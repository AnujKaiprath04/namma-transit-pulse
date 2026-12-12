"""Corridor geometry helpers (no database needed)."""

from __future__ import annotations

import itertools

import h3
import pytest

from app.corridors import CORRIDORS, _haversine_m, corridor_cells, sample_polyline


def test_sample_polyline_spacing_and_endpoints() -> None:
    wp = ((12.90, 77.60), (12.91, 77.60), (12.91, 77.61))
    pts = sample_polyline(wp, step_m=150)
    assert pts[0] == wp[0] and pts[-1] == wp[-1]
    gaps = [_haversine_m(a, b) for a, b in itertools.pairwise(pts)]
    assert max(gaps) <= 150


def test_haversine_known_distance() -> None:
    # 0.01 deg of latitude on a 6,371 km sphere is 1,112 m
    assert _haversine_m((12.90, 77.60), (12.91, 77.60)) == pytest.approx(1112, abs=1)


@pytest.mark.parametrize("corridor_id", list(CORRIDORS))
def test_corridor_cells_form_a_connected_path(corridor_id: str) -> None:
    cells = corridor_cells(corridor_id)
    assert len(cells) == len(set(cells))
    assert all(h3.get_resolution(c) == 8 for c in cells)
    # Consecutive cells touch: sampling every 150 m never jumps over a ~460 m hexagon.
    for a, b in itertools.pairwise(cells):
        assert h3.grid_distance(a, b) == 1


def test_corridors_sit_in_bengaluru() -> None:
    for c in CORRIDORS.values():
        for lat, lon in c.waypoints:
            assert 12.8 < lat < 13.15 and 77.45 < lon < 77.8
