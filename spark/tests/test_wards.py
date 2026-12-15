"""Ward coverage: point-in-polygon, walk access, the per-ward table and the export geometry."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd
import pytest
from pyspark.sql import SparkSession

from common.wards import (
    Ward,
    assign_wards,
    parse_wards,
    points_in_ring,
    points_in_ward,
    walk_access_share,
)
from jobs.export_serving import simplify_multipolygon
from jobs.ward_coverage import GOLD_COLUMNS, build, coverage_table


def square(lon0: float, lat0: float, size: float) -> list[list[float]]:
    return [
        [lon0, lat0],
        [lon0 + size, lat0],
        [lon0 + size, lat0 + size],
        [lon0, lat0 + size],
        [lon0, lat0],
    ]


def feature(
    no: int, name: str, pop: int, rings: list[list[list[float]]], **extra: Any
) -> dict[str, Any]:
    props = {"WARD_NO": no, "WARD_NAME": f" {name} ", "POP_TOTAL": pop, "ASS_CONST1": "Test"}
    props.update(extra)
    return {
        "type": "Feature",
        "properties": props,
        "geometry": {"type": "Polygon", "coordinates": rings},
    }


# Two ~2.2 km squares side by side; ward 1 has a hole in its middle.
HOLE = square(77.505, 12.905, 0.01)
COLLECTION: dict[str, Any] = {
    "type": "FeatureCollection",
    "features": [
        feature(1, "West", 20_000, [square(77.50, 12.90, 0.02), HOLE], AREA_SQ_KM=4.0),
        feature(2, "East", 40_000, [square(77.52, 12.90, 0.02)]),
    ],
}


@pytest.fixture()
def wards() -> list[Ward]:
    return parse_wards(COLLECTION)


def test_parse_wards(wards: list[Ward]) -> None:
    west, east = wards
    assert (west.ward_no, west.ward_name, west.population) == (1, "West", 20_000)
    assert west.area_sq_km == 4.0
    # No AREA_SQ_KM: computed from the ring, about 2.17 km x 2.21 km at this latitude.
    assert east.area_sq_km == pytest.approx(4.8, abs=0.2)
    assert east.bbox == pytest.approx((77.52, 12.90, 77.54, 12.92))
    geom = json.loads(west.geometry_json())
    assert geom["type"] == "MultiPolygon" and len(geom["coordinates"][0]) == 2


def test_parse_wards_rejects_bad_input() -> None:
    with pytest.raises(ValueError, match="FeatureCollection"):
        parse_wards({"type": "Feature"})
    dup = {"type": "FeatureCollection", "features": COLLECTION["features"] * 2}
    with pytest.raises(ValueError, match="duplicate"):
        parse_wards(dup)


def test_points_in_ring() -> None:
    ring = np.array(square(0, 0, 1), dtype=float)
    lon = np.array([0.5, 1.5, -0.1, 0.99])
    lat = np.array([0.5, 0.5, 0.5, 0.01])
    assert points_in_ring(lon, lat, ring).tolist() == [True, False, False, True]


def test_points_in_ward_subtracts_holes(wards: list[Ward]) -> None:
    west = wards[0]
    lon = np.array([77.501, 77.51, 77.519])
    lat = np.array([12.901, 12.91, 12.919])
    assert points_in_ward(lon, lat, west).tolist() == [True, False, True]


def test_assign_wards(wards: list[Ward]) -> None:
    lon = [77.501, 77.53, 77.51, 77.60]
    lat = [12.901, 12.91, 12.91, 12.91]
    # Ward 1, ward 2, inside ward 1's hole (no ward), outside the city.
    assert assign_wards(lon, lat, wards).tolist() == [1, 2, -1, -1]


def test_assign_wards_first_match_wins_on_shared_edges(wards: list[Ward]) -> None:
    east = wards[1]
    # An overlapping copy of ward 2 listed after it never steals its stops.
    clone = parse_wards(
        {
            "type": "FeatureCollection",
            "features": [feature(3, "Clone", 1, [square(77.52, 12.90, 0.02)])],
        }
    )[0]
    assert assign_wards([77.53], [12.91], [east, clone]).tolist() == [2]
    assert assign_wards([77.53], [12.91], [clone, east]).tolist() == [3]


def test_walk_access_share(wards: list[Ward]) -> None:
    east = wards[1]
    none = np.array([], dtype=float)
    assert walk_access_share(east, none, none) == 0.0
    # One stop in the middle of a ~2.2 km square: a 400 m circle covers about
    # pi * 0.4^2 / 4.8 = 10% of it.
    centre_lon, centre_lat = np.array([77.53]), np.array([12.91])
    assert walk_access_share(east, centre_lon, centre_lat) == pytest.approx(0.105, abs=0.02)
    # A stop just outside the ward still serves the strip along its edge.
    outside = walk_access_share(east, np.array([77.5405]), np.array([12.91]))
    assert 0.0 < outside < 0.1
    # A dense grid of stops covers everything.
    gx, gy = np.meshgrid(np.linspace(77.52, 77.54, 8), np.linspace(12.90, 12.92, 8))
    assert walk_access_share(east, gx.ravel(), gy.ravel()) == 1.0


def test_coverage_table(wards: list[Ward]) -> None:
    stops = pd.DataFrame(
        {
            "stop_id": ["a", "b", "c", "out"],
            "lat": [12.901, 12.919, 12.91, 12.91],
            "lon": [77.501, 77.519, 77.53, 77.70],
            "ward_no": [1, 1, 2, -1],
        }
    )
    departures = pd.DataFrame(
        {"stop_id": ["a", "b", "c", "out"], "weekday_departures": [100, 50, 400, 999]}
    )
    routes = pd.DataFrame({"ward_no": [1], "routes_serving": [3]})
    table = coverage_table(wards, stops, departures, routes).set_index("ward_no")

    assert table.loc[1, "stops"] == 2 and table.loc[2, "stops"] == 1
    assert table.loc[1, "weekday_departures"] == 150
    assert table.loc[1, "stops_per_10k"] == 1.0  # 2 stops / 20,000 residents
    assert table.loc[2, "stops_per_10k"] == 0.25  # 1 stop / 40,000 residents
    assert table.loc[2, "departures_per_1k"] == 10.0
    assert table.loc[1, "stops_per_sq_km"] == 0.5
    assert table.loc[1, "population_per_sq_km"] == 5000.0
    # Ward 2 has no row in the routes frame: 0, not NaN.
    assert table.loc[1, "routes_serving"] == 3 and table.loc[2, "routes_serving"] == 0
    # 1 = fewest stops per resident.
    assert table.loc[2, "coverage_rank"] == 1 and table.loc[1, "coverage_rank"] == 2
    assert 0 < table.loc[2, "walk_access_pct"] < 100
    assert set(GOLD_COLUMNS) <= set(table.reset_index().columns)


def test_build_counts_only_served_stops(spark: SparkSession, wards: list[Ward]) -> None:
    stops = spark.createDataFrame(
        [
            ("a", 12.901, 77.501),
            ("platform", 12.902, 77.502),  # listed in the feed, no departures
            ("c", 12.91, 77.53),
            ("out", 12.91, 77.70),
        ],
        "stop_id string, stop_lat double, stop_lon double",
    )
    frequency = spark.createDataFrame(
        [
            ("a", "weekday", 6, 40),
            ("a", "weekday", 7, 60),
            ("a", "sunday", 7, 500),
            ("platform", "weekday", 7, 0),
            ("c", "weekday", 8, 30),
            ("out", "weekday", 8, 10),
        ],
        "stop_id string, day_type string, hour int, departures long",
    )
    trips = spark.createDataFrame(
        [("t1", "r1"), ("t2", "r2"), ("t3", "r1")], "trip_id string, route_id string"
    )
    stop_times = spark.createDataFrame(
        [("t1", "a"), ("t2", "a"), ("t3", "c"), ("t2", "out")], "trip_id string, stop_id string"
    )
    rows = {
        r["ward_no"]: r for r in build(spark, wards, stops, stop_times, trips, frequency).collect()
    }
    assert rows[1]["stops"] == 1  # the platform entry is not counted
    assert rows[1]["weekday_departures"] == 100  # Sunday service is not counted
    assert rows[1]["routes_serving"] == 2
    assert rows[2]["stops"] == 1 and rows[2]["routes_serving"] == 1
    assert rows[2]["weekday_departures"] == 30


def test_simplify_multipolygon_keeps_rings_closed() -> None:
    # A square with 200 nearly collinear points along one edge.
    edge = [[77.50 + i * 0.0001, 12.90 + (1e-7 if i % 2 else 0)] for i in range(200)]
    ring = [*edge, [77.52, 12.92], [77.50, 12.92], edge[0]]
    geom = json.dumps({"type": "Polygon", "coordinates": [ring]})
    out = json.loads(simplify_multipolygon(geom, 20.0))
    assert out["type"] == "MultiPolygon"
    simple = out["coordinates"][0][0]
    assert 4 <= len(simple) < 10
    assert simple[0] == simple[-1]
    # Tiny rings are never reduced below a valid polygon.
    tiny = json.dumps({"type": "Polygon", "coordinates": [square(77.5, 12.9, 0.00001)]})
    assert len(json.loads(simplify_multipolygon(tiny, 20.0))["coordinates"][0][0]) >= 4
