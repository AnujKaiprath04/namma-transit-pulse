"""ETA endpoint: timetable fallback, a published model, and refusing a mismatched model."""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np
import psycopg
import pytest
import xgboost as xgb
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app.eta import FEATURES, MODEL_NAME


def _constant_model(value: float, features: list[str]) -> bytes:
    """A booster that predicts `value` for everything (enough to check the plumbing)."""
    rng = np.random.default_rng(0)
    x = rng.normal(size=(200, len(features)))
    dm = xgb.DMatrix(x, label=np.full(200, value), feature_names=features)
    booster = xgb.train({"objective": "reg:squarederror", "max_depth": 1}, dm, num_boost_round=30)
    return bytes(booster.save_raw(raw_format="json"))


@pytest.fixture()
def publish(test_db: str) -> Iterator[object]:
    """Insert model rows for one test and remove them afterwards."""

    def _publish(version: str, features: list[str], value: float) -> None:
        with psycopg.connect(test_db, autocommit=True) as conn:
            conn.execute(
                "INSERT INTO serving.ml_models (model_name, version, features, metrics, model) "
                "VALUES (%s, %s, %s, %s, %s)",
                (
                    MODEL_NAME,
                    version,
                    Jsonb(features),
                    Jsonb(
                        {
                            "target": "ratio",
                            "typical_speed_kmph": 18.0,
                            "rows": {"train": 100, "valid": 10, "test": 20},
                            "test_period": {
                                "from": "2026-12-14T00:00:00",
                                "to": "2026-12-14T06:00:00",
                            },
                            "segment": {"xgboost": {"mae_s": 12.0}, "timetable": {"mae_s": 20.0}},
                            "horizon": {"xgboost": {"mae_5_stops_s": 50.0}},
                            "feature_importance": {f: 0.1 for f in features},
                        }
                    ),
                    _constant_model(value, features),
                ),
            )

    yield _publish
    with psycopg.connect(test_db, autocommit=True) as conn:
        conn.execute("DELETE FROM serving.ml_models")


def test_eta_falls_back_to_timetable_without_a_model(client: TestClient) -> None:
    body = client.get("/vehicles/KA01/eta").json()
    assert body["source"] == "timetable" and body["model_version"] is None
    # KA01 is 500 m along a 1,500 m segment the timetable gives 300 s: 2/3 of it remains.
    first, second = body["stops"]
    assert first["stop_id"] == "ST2" and first["stop_name_kn"] == "ಮಡಿವಾಳ"
    assert first["distance_m"] == pytest.approx(1000.0)
    assert first["eta_s"] == pytest.approx(200.0, abs=0.5)
    assert second["stop_id"] == "ST3" and second["eta_s"] == pytest.approx(500.0, abs=0.5)
    assert second["timetable_s"] == pytest.approx(500.0, abs=0.5)


def test_eta_uses_the_published_model(client: TestClient, publish: object) -> None:
    publish("v1", FEATURES, 1.5)  # type: ignore[operator]
    body = client.get("/vehicles/KA01/eta", params={"limit": 1}).json()
    assert body["source"] == "model" and body["model_version"] == "v1"
    (stop,) = body["stops"]
    # The model says segments take 1.5x their timetable time.
    assert stop["eta_s"] == pytest.approx(300.0, rel=0.02)
    assert stop["timetable_s"] == pytest.approx(200.0, abs=0.5)

    info = client.get("/models/eta").json()
    assert info["version"] == "v1" and info["segment"]["xgboost"]["mae_s"] == 12.0


def test_model_with_other_features_is_refused(client: TestClient, publish: object) -> None:
    publish("bad", [*FEATURES[:-1], "something_else"], 3.0)  # type: ignore[operator]
    assert client.get("/vehicles/KA01/eta").json()["source"] == "timetable"
    assert client.get("/models/eta").status_code == 404


def test_eta_for_unknown_or_finished_bus(client: TestClient) -> None:
    assert client.get("/vehicles/NOPE/eta").status_code == 404
    # KA02 is 2,500 m along: one stop left on its route.
    stops = client.get("/vehicles/KA02/eta").json()["stops"]
    assert [s["stop_id"] for s in stops] == ["ST3"]
