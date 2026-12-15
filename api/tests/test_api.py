"""Endpoint tests against a real Postgres loaded with a tiny network (see conftest)."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.corridors import corridor_cells
from app.main import create_app

from apitest_support import SIM_NOW, FakeControl, make_settings


# ---------------------------------------------------------------- health / pipeline
def test_health_ok(client: TestClient) -> None:
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["postgres"]["ok"] and body["kafka"]["ok"]
    assert body["last_stream_batch_at"] is not None
    assert body["last_export_at"] is not None


def test_health_degraded_without_kafka(client: TestClient, control: FakeControl) -> None:
    control.kafka_up = False
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "degraded"


def test_health_down_without_postgres(control: FakeControl) -> None:
    bad = "host=localhost port=1 dbname=x user=x password=x connect_timeout=1"
    app = create_app(make_settings(bad), control=control)
    with TestClient(app) as c:
        r = c.get("/health")
    assert r.status_code == 503
    assert r.json()["status"] == "down"


def test_pipeline_status(client: TestClient) -> None:
    body = client.get("/pipeline/status").json()
    jobs = {r["job_name"] for r in body["latest_runs"]}
    assert jobs == {"export_serving", "stream_positions.live"}
    # oldest first, for a time-series chart
    assert [b["batch_id"] for b in body["stream_batches"]] == [7, 8]
    assert body["stream_batches"][1]["duration_s"] == 7.0
    fresh = {f["table"]: f for f in body["freshness"]}
    assert fresh["serving.live_vehicles"]["rows"] == 4
    assert fresh["serving.live_vehicles"]["age_s"] < 600
    [quality] = body["quality_checks"]
    assert (quality["job_name"], quality["status"]) == ("quality.silver.stops", "failed")
    assert quality["details"]["failed_critical"] == 1
    # newest first per DAG, and DAG / quality rows stay out of latest_runs
    assert [(r["job_name"], r["status"]) for r in body["dag_runs"]] == [
        ("airflow.weather", "success"),
        ("airflow.weather", "failed"),
    ]


# ---------------------------------------------------------------- routes and stops
@pytest.mark.parametrize("term", ["500d", "500-D", "500 D"])
def test_route_search_ignores_punctuation(client: TestClient, term: str) -> None:
    names = [r["route_short_name"] for r in client.get("/routes", params={"search": term}).json()]
    assert names[0] == "500-D"
    assert "V-500D" in names
    assert "335-E" not in names


def test_route_search_by_place_and_default_order(client: TestClient) -> None:
    by_place = client.get("/routes", params={"search": "kadugodi"}).json()
    assert [r["route_id"] for r in by_place] == ["R335E"]
    busiest = client.get("/routes", params={"limit": 2}).json()
    assert [r["route_id"] for r in busiest] == ["R500D", "RV500D"]


def test_route_search_escapes_like_wildcards(client: TestClient) -> None:
    assert client.get("/routes", params={"search": "%"}).json() == []


def test_route_detail(client: TestClient) -> None:
    body = client.get("/routes/R500D").json()
    assert body["route"]["route_short_name"] == "500-D"
    d0, d1 = body["directions"]
    assert d0["headsign"] == "Hebbala"
    assert d0["shape"]["type"] == "Feature"
    assert d0["shape"]["geometry"]["coordinates"][0] == [77.62, 12.917]
    assert [s["stop_id"] for s in d0["stops"]] == ["ST1", "ST2", "ST3"]
    assert d0["stops"][1]["stop_name_kn"] == "ಮಡಿವಾಳ"
    assert [s["stop_id"] for s in d1["stops"]] == ["ST3", "ST1"]


def test_route_detail_404(client: TestClient) -> None:
    assert client.get("/routes/nope").status_code == 404
    assert client.get("/routes/nope/headways").status_code == 404


def test_route_headways(client: TestClient) -> None:
    body = client.get("/routes/R500D/headways").json()
    assert [h["hour"] for h in body["hours"]] == [8, 9]
    assert body["hours"][1]["bunching_rate"] == 0.5
    assert body["stop_delays"][1] == {
        "direction_id": 0,
        "stop_sequence": 2,
        "stop_name": "Madiwala",
        "avg_delay_s": 120.0,
        "p90_delay_s": 400.0,
        "observations": 35,
    }


def test_stops_near(client: TestClient) -> None:
    body = client.get("/stops/near", params={"lat": 12.918, "lon": 77.622, "radius": 2000}).json()
    assert [s["stop_id"] for s in body] == ["ST1", "ST2"]  # nearest first; Hebbala is 13 km
    assert body[0]["distance_m"] == pytest.approx(111, abs=5)
    assert body[0]["stop_name_kn"]
    small = client.get("/stops/near", params={"lat": 12.918, "lon": 77.622, "radius": 50})
    assert small.json() == []
    too_far = client.get("/stops/near", params={"lat": 12.9, "lon": 77.6, "radius": 99999})
    assert too_far.status_code == 422


def test_network_stats(client: TestClient) -> None:
    body = client.get("/network/stats").json()
    assert (body["routes"], body["stops"], body["trips_per_weekday"]) == (3, 4, 729)
    assert body["median_route_km"] == 38.1
    hist = {b["min_km"]: b["routes"] for b in body["length_histogram"]}
    assert hist[25] == 1 and hist[35] == 2 and sum(hist.values()) == 3
    assert body["length_histogram"][-1]["max_km"] is None
    assert body["service_classes"][0] == {
        "service_class": "Ordinary",
        "routes": 2,
        "trips_per_weekday": 444,
    }
    assert body["busiest_stops"][0]["stop_id"] == "KBS"


def test_ward_coverage(client: TestClient) -> None:
    body = client.get("/network/wards").json()
    assert body["type"] == "FeatureCollection"
    assert [f["properties"]["ward_no"] for f in body["features"]] == [7, 151]
    first = body["features"][0]
    assert first["geometry"]["type"] == "MultiPolygon"
    assert first["properties"]["coverage_rank"] == 1
    assert body["population"] == 70000
    assert body["stops_in_wards"] == 23
    assert body["median_stops_per_10k"] == 3.0
    # Byatarayanapura (30k residents) has under half its area within 400 m of a stop.
    assert body["population_low_walk_access_pct"] == round(100 * 30000 / 70000, 1)
    assert "Census 2011" in body["source"]


def test_metro_network(client: TestClient) -> None:
    body = client.get("/network/metro").json()
    assert [line["line_name"] for line in body["lines"]] == ["Purple", "Green"]
    assert body["lines"][0]["coords"][0] == [77.70, 12.99]
    # Weakest bus link first.
    assert [s["station_name"] for s in body["stations"]] == [
        "Hoodi",
        "Sri Sathya Sai Hospital",
        "Majestic",
    ]
    majestic = body["stations"][-1]
    assert majestic["lines"] == ["GREEN", "PURPLE"] and majestic["is_interchange"]
    assert majestic["feeder_routes"] is None
    assert body["median_nearest_bus_stop_m"] == 130.0
    assert body["median_peak_buses_per_hour"] == 132.0
    assert body["stations_with_feeder"] == 2
    assert "ODbL" in body["source"]


def test_stops_frequency(client: TestClient) -> None:
    body = client.get("/stops/frequency").json()
    assert body["columns"] == ["lon", "lat", "weekday_departures"]
    assert len(body["stops"]) == 4
    assert body["stops"][-1] == [77.5714, 12.9775, 9000]


# ---------------------------------------------------------------- live
def test_vehicles_live_hides_stale_buses(client: TestClient) -> None:
    ids = [v["vehicle_id"] for v in client.get("/vehicles/live").json()]
    assert ids == ["KA01", "KA02", "KA03"]


def test_vehicles_live_filters(client: TestClient) -> None:
    in_box = client.get("/vehicles/live", params={"bbox": "77.59,12.94,77.61,12.96"}).json()
    assert [v["vehicle_id"] for v in in_box] == ["KA02"]
    on_route = client.get("/vehicles/live", params={"route_id": "R335E"}).json()
    assert [v["vehicle_id"] for v in on_route] == ["KA03"]
    assert client.get("/vehicles/live", params={"bbox": "1,2,3"}).status_code == 422
    assert client.get("/vehicles/live", params={"bbox": "3,2,1,4"}).status_code == 422


def test_alerts(client: TestClient) -> None:
    all_alerts = client.get("/alerts").json()
    assert [a["alert_id"] for a in all_alerts] == ["A2", "A1", "A3"]  # newest first
    assert all_alerts[1]["route_short_name"] == "500-D"
    stalls = client.get("/alerts", params={"type": "stall"}).json()
    assert [a["alert_id"] for a in stalls] == ["A2"]
    since = (SIM_NOW - timedelta(minutes=10)).isoformat()
    assert len(client.get("/alerts", params={"since": since}).json()) == 2
    assert client.get("/alerts", params={"type": "fire"}).status_code == 422


def test_network_summary(client: TestClient) -> None:
    body = client.get("/network/summary").json()
    assert body["active_buses"] == 3
    assert body["avg_delay_s"] == pytest.approx((0 + 600 - 30) / 3, abs=0.1)
    # On time = 1 min early .. 5 min late: KA01 (0 s) and KA03 (-30 s), not KA02 (600 s).
    assert body["on_time_pct"] == pytest.approx(66.7, abs=0.1)
    assert body["alerts_last_hour"] == {"bunching": 1, "stall": 1, "congestion": 1}
    assert body["routes_active"] == 2
    assert body["sim_time"].startswith("2025-12-08T03:30")
    assert body["network"] == {"routes": 3, "stops": 4}


# ---------------------------------------------------------------- corridors
def test_corridor_list(client: TestClient) -> None:
    body = client.get("/corridors").json()
    assert {c["corridor_id"] for c in body} == {
        "orr-east",
        "hosur-road",
        "bellary-road",
        "old-madras-road",
        "mysore-road",
    }
    assert all(c["cells"] > 5 and c["length_km"] > 5 for c in body)


def test_corridor_speed(client: TestClient) -> None:
    hosur = corridor_cells("hosur-road")
    body = client.get("/corridors/speed", params={"corridor": "hosur-road"}).json()
    assert {h["h3_cell"] for h in body["hexes"]} == {hosur[0], hosur[1]}
    one = {h["h3_cell"]: h for h in body["hexes"]}[hosur[1]]
    # observation-weighted over hours: (20*300 + 8*50) / 350
    assert one["avg_speed_kmph"] == pytest.approx(18.29, abs=0.01)
    assert one["boundary"] is None
    at9 = client.get(
        "/corridors/speed", params={"hour": 9, "weekday": 1, "geometry": "true"}
    ).json()
    assert len(at9["hexes"]) == 3
    assert len(at9["hexes"][0]["boundary"]) == 7  # closed hexagon ring
    assert client.get("/corridors/speed", params={"corridor": "nowhere"}).status_code == 404
    assert client.get("/corridors/speed", params={"hour": 24}).status_code == 422


def test_corridor_heatmap(client: TestClient) -> None:
    body = client.get("/corridors/hosur-road/heatmap").json()
    assert body["corridor"]["corridor_id"] == "hosur-road"
    cells = {(c["weekday"], c["hour"]): c for c in body["cells"]}
    assert cells[(1, 9)]["avg_speed_kmph"] == pytest.approx((10 * 100 + 20 * 300) / 400)
    assert cells[(1, 9)]["observations"] == 400
    assert cells[(5, 18)]["avg_speed_kmph"] == 8.0
    assert client.get("/corridors/nowhere/heatmap").status_code == 404


# ---------------------------------------------------------------- what-if
def test_whatif_publishes_controls(client: TestClient, control: FakeControl) -> None:
    r = client.put("/whatif/rain", json={"rain_mm_per_h": 20})
    assert r.status_code == 200 and r.json()["rain_mm_per_h"] == 20
    assert client.put("/whatif/speedup", json={"speedup": 30}).json()["speedup"] == 30
    b = client.post("/whatif/breakdown", json={"route_short_name": "500-D"})
    assert b.status_code == 202
    assert b.json()["duration_s"] == 900
    client.post("/whatif/reset")
    assert [k for k, _ in control.published] == [
        "rain",
        "speedup",
        "breakdown",
        "rain",
        "paused",
    ]
    assert control.published[2][1] == {
        "id": b.json()["id"],
        "route_short_name": "500-D",
        "duration_s": 900,
    }
    assert client.get("/whatif").json()["rain_mm_per_h"] == 0


def test_whatif_validation(client: TestClient, control: FakeControl) -> None:
    assert client.put("/whatif/rain", json={"rain_mm_per_h": 500}).status_code == 422
    assert client.put("/whatif/speedup", json={"speedup": 0}).status_code == 422
    assert client.post("/whatif/breakdown", json={}).status_code == 422
    assert control.published == []


def test_whatif_can_be_disabled(test_db: str, control: FakeControl) -> None:
    app = create_app(make_settings(test_db, whatif_enabled=False), control=control)
    with TestClient(app) as c:
        assert c.put("/whatif/rain", json={"rain_mm_per_h": 5}).status_code == 403
        assert c.get("/whatif").json()["enabled"] is False
    assert control.published == []


# ---------------------------------------------------------------- websocket
def test_ws_live_snapshot_then_updates(client: TestClient, test_db: str) -> None:
    with client.websocket_connect("/ws/live") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"
        assert {v["vehicle_id"] for v in snap["vehicles"]} == {"KA01", "KA02", "KA03"}
        assert len(snap["alerts"]) == 3
        assert "rain_mm_per_h" in snap["conditions"]

        # The stream moves one bus and drops another.
        with psycopg.connect(test_db, autocommit=True) as conn:
            conn.execute(
                "UPDATE serving.live_vehicles SET lat = 12.93, event_ts = %s, updated_at = now() "
                "WHERE vehicle_id = 'KA01'",
                (SIM_NOW + timedelta(seconds=10),),
            )
            conn.execute(
                "UPDATE serving.live_vehicles SET updated_at = %s WHERE vehicle_id = 'KA03'",
                (datetime.now(UTC) - timedelta(hours=1),),
            )
        deadline = time.monotonic() + 5
        update = ws.receive_json()
        while update["type"] != "update" and time.monotonic() < deadline:
            update = ws.receive_json()
        assert [v["vehicle_id"] for v in update["vehicles"]] == ["KA01"]
        assert update["vehicles"][0]["lat"] == 12.93
        assert update["removed"] == ["KA03"]
        # restore for other tests
        with psycopg.connect(test_db, autocommit=True) as conn:
            conn.execute(
                "UPDATE serving.live_vehicles SET lat = 12.92, event_ts = %s, updated_at = now() "
                "WHERE vehicle_id IN ('KA01', 'KA03')",
                (SIM_NOW,),
            )
            conn.execute(
                "UPDATE serving.live_vehicles SET event_ts = %s WHERE vehicle_id = 'KA03'",
                (SIM_NOW - timedelta(seconds=20),),
            )
