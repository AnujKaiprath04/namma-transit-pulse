"""Namma Metro: feed parsing, stations and lines, and bus access per station."""

from __future__ import annotations

import io
import json
import zipfile

import numpy as np
import pandas as pd
import pytest
from pyspark.sql import SparkSession

from common.metro import (
    feed_version,
    haversine_matrix,
    lines,
    read_feed,
    station_access,
    stations,
    stations_within,
)
from jobs.export_serving import simplify_path
from jobs.metro_gtfs import ACCESS_COLUMNS, bus_inputs, line_frame, station_frame

# Two lines crossing at X (an interchange). A and B are on line P, C on line G.
# B has an entrance 300 m east of its platform; A has no entrance in OpenStreetMap.
FILES = {
    "routes.txt": (
        "route_id,route_short_name,route_long_name,route_type,route_color\n"
        "P,Purple,A - X,1,8c2877\n"
        "G,Green,X - C,1,009933\n"
    ),
    "stops.txt": (
        "stop_id,stop_name,stop_lat,stop_lon,location_type,parent_station\n"
        "A,Alpha,12.95,77.50,1,\n"
        "A_PF1,Alpha platform,12.95,77.50,,A\n"
        "X,Cross,12.95,77.52,1,\n"
        "X_PF1,Cross P platform,12.95,77.52,,X\n"
        "X_PF2,Cross G platform,12.95,77.52,,X\n"
        "X_A,Cross - Entrance A,12.9502,77.5201,2,X\n"
        "C,Charlie,12.97,77.52,1,\n"
        "C_PF1,Charlie platform,12.97,77.52,,C\n"
        "C_A,Charlie - Entrance A,12.97,77.5228,2,C\n"
        "Z,Unbuilt,12.99,77.60,1,\n"
    ),
    "trips.txt": (
        "route_id,service_id,trip_id,shape_id,direction_id\n"
        "P,wk,p1,sp_long,0\n"
        "P,wk,p2,sp_short,0\n"
        "P,sun,p3,sp_long,0\n"
        "G,wk,g1,sg,0\n"
    ),
    "stop_times.txt": (
        "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
        "p1,08:00:00,08:00:30,A_PF1,1\n"
        "p1,08:05:00,08:05:30,X_PF1,2\n"
        "p2,24:10:00,24:10:30,A_PF1,1\n"
        "p2,24:15:00,24:15:30,X_PF1,2\n"
        "p3,09:00:00,09:00:30,A_PF1,1\n"
        "p3,09:05:00,09:05:30,X_PF1,2\n"
        "g1,09:00:00,09:00:30,X_PF2,1\n"
        "g1,09:06:00,09:06:30,C_PF1,2\n"
    ),
    "calendar.txt": (
        "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
        "wk,1,1,1,1,1,0,0,20260101,20271231\n"
        "sun,0,0,0,0,0,0,1,20260101,20271231\n"
    ),
    "shapes.txt": (
        "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n"
        "sp_long,12.95,77.50,1\nsp_long,12.95,77.51,2\nsp_long,12.95,77.52,3\n"
        "sp_short,12.95,77.51,1\nsp_short,12.95,77.52,2\n"
        "sg,12.95,77.52,1\nsg,12.97,77.52,2\n"
    ),
    "translations.txt": (
        "table_name,field_name,language,translation,record_id\nstops,stop_name,kn,ಕ್ರಾಸ್,X\n"
    ),
    "feed_info.txt": "feed_publisher_name,feed_version\nTest,20261205\n",
}


def make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, body in files.items():
            z.writestr(f"gtfs/{name}", body)
    return buf.getvalue()


@pytest.fixture(scope="module")
def zip_bytes() -> bytes:
    return make_zip(FILES)


@pytest.fixture(scope="module")
def station_df(zip_bytes: bytes) -> pd.DataFrame:
    return stations(read_feed(zip_bytes)).set_index("station_id", drop=False)


def test_read_feed_and_version(zip_bytes: bytes) -> None:
    feed = read_feed(zip_bytes)
    assert set(feed) >= {"routes", "stops", "trips", "stop_times", "calendar", "shapes"}
    assert feed["routes"]["route_color"].tolist() == ["8c2877", "009933"]
    assert feed_version(feed, zip_bytes) == "20261205"
    del feed["feed_info"]
    assert feed_version(feed, zip_bytes).startswith("sha256-")


def test_read_feed_requires_core_files() -> None:
    broken = {k: v for k, v in FILES.items() if k != "stop_times.txt"}
    with pytest.raises(ValueError, match="stop_times"):
        read_feed(make_zip(broken))


def test_stations(station_df: pd.DataFrame) -> None:
    # Z has no trains, so it is not a station yet.
    assert sorted(station_df.index) == ["A", "C", "X"]
    x = station_df.loc["X"]
    assert x["lines"] == ["G", "P"] and x["is_interchange"]
    assert x["station_name_kn"] == "ಕ್ರಾಸ್"
    # Weekday departures only, and never a trip's last stop: X departs only on g1.
    assert x["weekday_trains"] == 1
    a = station_df.loc["A"]
    assert a["weekday_trains"] == 2  # p1 and p2; p3 is Sunday-only
    assert a["first_train"] == "08:00"
    assert a["last_train"] == "00:10"  # 24:10:30 wraps past midnight
    assert a["peak_trains_per_hour"] == 0.5  # one departure between 08:00 and 09:59
    # No entrance in the feed: the station point stands in.
    assert a["entrances"] == [[77.5, 12.95]]
    assert station_df.loc["C", "entrances"] == [[77.5228, 12.97]]
    assert station_df.loc["C", "weekday_trains"] == 0
    assert pd.isna(station_df.loc["C", "first_train"])


def test_lines_pick_the_longest_weekday_shape(zip_bytes: bytes) -> None:
    ln = lines(read_feed(zip_bytes)).set_index("route_id")
    assert ln.loc["P", "color"] == "#8C2877"
    assert ln.loc["P", "line_name"] == "Purple"
    assert ln.loc["P", "weekday_trips"] == 2
    assert ln.loc["P", "stations"] == 2
    assert len(ln.loc["P", "coords"]) == 3  # sp_long, not the short-loop shape
    assert ln.loc["P", "length_km"] == pytest.approx(2.17, abs=0.02)


def test_haversine_matrix() -> None:
    d = haversine_matrix([12.95, 12.95], [77.50, 77.50], [12.95, 12.96], [77.51, 77.50])
    assert d.shape == (2, 2)
    # 0.01 degrees of longitude at 12.95 N is about 1.08 km; of latitude, 1.11 km.
    assert d[0, 0] == pytest.approx(1084, abs=5)
    assert d[0, 1] == pytest.approx(1112, abs=5)


def test_station_access(station_df: pd.DataFrame) -> None:
    bus_stops = pd.DataFrame(
        {
            "stop_id": ["b1", "b2", "b3", "far"],
            "stop_name": ["Cross Metro", "Cross Junction", "Charlie Gate", "Faraway"],
            # b1 next to X; b2 350 m north of X; b3 100 m east of C's entrance, but
            # about 400 m from C's platform; far is 5 km away.
            "lat": [12.9501, 12.95315, 12.97, 13.0],
            "lon": [77.5201, 77.52, 77.5237, 77.52],
            "weekday_departures": [100, 50, 30, 999],
            "peak_departures": [20, 10, 6, 99],
        }
    )
    stop_routes = pd.DataFrame(
        {
            "stop_id": ["b1", "b1", "b2", "b2", "b3"],
            "route_id": ["r1", "r2", "r3", "r4", "r5"],
            "route_short_name": ["MF-10", "MF-10 D24G-KDG", "MF-2", "500-D", "MF-9"],
        }
    )
    acc = station_access(station_df.reset_index(drop=True), bus_stops, stop_routes).set_index(
        "station_id"
    )
    x = acc.loc["X"]
    assert x["bus_stops_400m"] == 2
    # MF-10 and its depot variant are one public route.
    assert x["bus_routes_400m"] == 3
    assert x["feeder_routes_400m"] == 2
    assert x["feeder_routes"] == "MF-2, MF-10"  # natural order
    assert x["bus_departures_400m"] == 150
    assert x["peak_bus_departures_per_hour"] == 15.0
    assert x["nearest_bus_stop"] == "Cross Metro"
    assert x["nearest_bus_stop_m"] < 20
    # C is measured from its entrance, so b3 counts.
    assert acc.loc["C", "bus_stops_400m"] == 1
    assert acc.loc["C", "nearest_bus_stop_m"] == pytest.approx(100, abs=5)
    # A has nothing within 400 m.
    a = acc.loc["A"]
    assert (a["bus_stops_400m"], a["bus_routes_400m"]) == (0, 0)
    assert pd.isna(a["feeder_routes"])
    assert a["nearest_bus_stop_m"] > 2000
    # 1 = fewest peak buses an hour.
    assert acc["access_rank"].to_dict() == {"A": 1, "C": 2, "X": 3}
    assert "entrances" not in acc.columns


def test_stations_within(station_df: pd.DataFrame) -> None:
    hit = stations_within(station_df, [12.9501, 13.2], [77.5201, 77.52], 400)
    assert hit.tolist() == [True, False]
    assert stations_within(station_df, [], [], 400).tolist() == []


def test_frames_serialise_geometry(station_df: pd.DataFrame, zip_bytes: bytes) -> None:
    sf = station_frame(station_df.reset_index(drop=True))
    assert json.loads(sf.loc[0, "entrances"])["type"] == "MultiPoint"
    lf = line_frame(lines(read_feed(zip_bytes)))
    assert json.loads(lf.loc[0, "coords"])[0] == [77.5, 12.95]


def test_simplify_path_keeps_ends() -> None:
    line = [[77.50 + i * 0.0001, 12.95 + (1e-7 if i % 2 else 0)] for i in range(100)]
    out = json.loads(simplify_path(json.dumps(line), 10.0))
    assert out[0] == line[0] and out[-1] == [round(line[-1][0], 6), round(line[-1][1], 6)]
    assert len(out) == 2
    assert json.loads(simplify_path("[[77.5, 12.9]]")) == [[77.5, 12.9]]


def test_bus_inputs(spark: SparkSession, station_df: pd.DataFrame) -> None:
    frequency = spark.createDataFrame(
        [
            ("b1", "weekday", 8, 12, "Cross Metro", 12.9501, 77.5201),
            ("b1", "weekday", 9, 8, "Cross Metro", 12.9501, 77.5201),
            ("b1", "weekday", 18, 30, "Cross Metro", 12.9501, 77.5201),
            ("b1", "sunday", 8, 99, "Cross Metro", 12.9501, 77.5201),
            ("far", "weekday", 8, 5, "Faraway", 13.2, 77.52),
        ],
        "stop_id string, day_type string, hour int, departures long, stop_name string,"
        " stop_lat double, stop_lon double",
    )
    stop_times = spark.createDataFrame(
        [("t1", "b1"), ("t2", "b1"), ("t3", "far")], "trip_id string, stop_id string"
    )
    trips = spark.createDataFrame(
        [("t1", "r1"), ("t2", "r2"), ("t3", "r3")], "trip_id string, route_id string"
    )
    routes = spark.createDataFrame(
        [("r1", "MF-10"), ("r2", "500-D"), ("r3", "MF-1")],
        "route_id string, route_short_name string",
    )
    stops, stop_routes = bus_inputs(
        spark, station_df.reset_index(drop=True), frequency, stop_times, trips, routes
    )
    b1 = stops.set_index("stop_id").loc["b1"]
    assert (b1["weekday_departures"], b1["peak_departures"]) == (50, 20)
    assert set(stops["stop_id"]) == {"b1", "far"}
    # Only stops near a station are joined to the stop times.
    assert sorted(stop_routes["route_short_name"]) == ["500-D", "MF-10"]
    acc = station_access(station_df.reset_index(drop=True), stops, stop_routes)
    assert set(ACCESS_COLUMNS) - {"_built_at"} <= set(acc.columns)
    assert np.isfinite(acc["nearest_bus_stop_m"]).all()
