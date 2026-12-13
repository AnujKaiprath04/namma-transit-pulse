"""Bus ETAs to upcoming stops from the XGBoost segment model (spark/jobs/train_eta.py).

Why the model lives in Postgres and is predicted here: an ETA is asked for one bus at a time
(the bus popup), needs the bus's live delay, and must answer in milliseconds. The training job
writes each model version to `serving.ml_models`; this module loads the newest one, checks its
feature list matches the one built here, and reloads when a newer version appears. Prediction
for ten segments of one bus takes well under a millisecond.

Features are frozen at the moment of the question, as in training's horizon evaluation: the
bus's current schedule deviation is used for every downstream segment, and the hour is the
hour the bus is expected to enter each segment.

Without a model (fresh install, or the model failed its baseline check), ETAs fall back to
the timetable shifted by the bus's current delay, and the response says so.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import xgboost as xgb

from app.db import Database, Row

log = logging.getLogger("api.eta")

IST = ZoneInfo("Asia/Kolkata")
MODEL_NAME = "eta_segment"
RELOAD_EVERY_S = 60.0

# Must match spark/common/eta.py (FEATURES, SERVICE_CLASS_CODES); a model trained with a
# different feature list is refused rather than fed columns in the wrong order.
FEATURES: list[str] = [
    "seg_length_m",
    "sched_s",
    "hour",
    "day_type",
    "seq_frac",
    "mid_lat",
    "mid_lon",
    "service_class_code",
    "entry_delay_s",
]
SERVICE_CLASS_CODES: dict[str, int] = {
    "Ordinary": 0,
    "Ordinary Express": 1,
    "Express Vistara": 2,
    "Vajra": 3,
    "Vajra Vistara": 4,
    "Vayu Vajra": 5,
}


def day_type(isoweekday: int) -> int:
    """0 Monday-Friday, 1 Saturday, 2 Sunday (same as spark/common/eta.py)."""
    return 0 if isoweekday <= 5 else isoweekday - 5


DEFAULT_KMPH = 18.0  # reference speed for segments the timetable gives zero seconds


@dataclass
class LoadedModel:
    version: str
    trained_at: datetime
    metrics: dict[str, Any]
    booster: xgb.Booster

    @property
    def target(self) -> str:
        return str(self.metrics.get("target", "ratio"))

    @property
    def typical_kmph(self) -> float:
        return float(self.metrics.get("typical_speed_kmph") or DEFAULT_KMPH)


@dataclass
class ModelStore:
    """Newest ETA model from Postgres, checked for a newer version at most once a minute."""

    db: Database
    model: LoadedModel | None = None
    _checked_at: float = field(default=-1e9)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def get(self) -> LoadedModel | None:
        if time.monotonic() - self._checked_at < RELOAD_EVERY_S:
            return self.model
        async with self._lock:
            if time.monotonic() - self._checked_at >= RELOAD_EVERY_S:
                await self._refresh()
                self._checked_at = time.monotonic()
        return self.model

    async def _refresh(self) -> None:
        try:
            latest = await self.db.fetch_one(
                "SELECT version FROM serving.ml_models WHERE model_name = %s "
                "ORDER BY trained_at DESC LIMIT 1",
                (MODEL_NAME,),
            )
        except Exception as exc:  # table missing before db-migrate: no model
            log.warning("cannot read serving.ml_models: %s", exc)
            return
        if latest is None or (self.model and self.model.version == latest["version"]):
            return
        row = await self.db.fetch_one(
            "SELECT version, trained_at, features, metrics, model FROM serving.ml_models "
            "WHERE model_name = %s AND version = %s",
            (MODEL_NAME, latest["version"]),
        )
        if row is None:
            return
        if list(row["features"]) != FEATURES:
            log.error(
                "model %s has features %s, expected %s: ignored",
                row["version"],
                row["features"],
                FEATURES,
            )
            return
        booster = xgb.Booster()
        booster.load_model(bytearray(row["model"]))
        self.model = LoadedModel(row["version"], row["trained_at"], row["metrics"], booster)
        log.info("loaded ETA model %s", row["version"])


@dataclass(frozen=True)
class StopEta:
    stop_sequence: int
    stop_id: str
    stop_name: str
    stop_name_kn: str | None
    distance_m: float
    eta_s: float
    timetable_s: float


def reference_seconds(length_m: np.ndarray, sched_s: np.ndarray, kmph: float) -> np.ndarray:
    """What the model's ratio target is relative to: timetable time, or length at typical speed."""
    by_speed = length_m / (kmph / 3.6)
    return np.where(sched_s > 0, sched_s, by_speed)


def predict_etas(
    vehicle: Row,
    stops: list[Row],
    service_class: str | None,
    model: LoadedModel | None,
    limit: int,
) -> list[StopEta]:
    """ETAs from the bus's position to its next `limit` stops.

    `stops` are the route direction's stops in order (stop_sequence, stop_id, stop_name,
    stop_name_kn, lat, lon, dist_m, sched_offset_s); `vehicle` is its live row.
    """
    dist = np.array([float(s["dist_m"] or 0.0) for s in stops])
    offset = np.array([float(s["sched_offset_s"] or 0.0) for s in stops])
    bus_d = float(vehicle["dist_along_shape_m"] or 0.0)
    nxt = int(np.searchsorted(dist, bus_d, side="right"))
    if nxt == 0 or nxt >= len(stops):
        # Before the first stop's position or past the last one: nothing sensible to predict.
        return []
    last = min(nxt + limit, len(stops))
    seg_from = np.arange(nxt - 1, last - 1)  # segment j runs from stop j to stop j + 1
    length = dist[seg_from + 1] - dist[seg_from]
    sched = np.maximum(offset[seg_from + 1] - offset[seg_from], 0.0)
    kmph = model.typical_kmph if model else DEFAULT_KMPH
    ref = reference_seconds(np.maximum(length, 1.0), sched, kmph)
    # The bus is part-way along its first segment.
    remaining = np.ones(len(seg_from))
    remaining[0] = np.clip((dist[nxt] - bus_d) / max(length[0], 1.0), 0.0, 1.0)

    delay = float(vehicle["schedule_deviation_s"] or 0.0)
    now: datetime = vehicle["event_ts"]
    if model is None:
        seg_s = ref
    else:
        n = len(stops)
        base = np.column_stack(
            [
                length,
                sched,
                np.zeros(len(seg_from)),  # hour, filled below
                np.zeros(len(seg_from)),  # day type, filled below
                seg_from / max(n - 1, 1),
                [(stops[j]["lat"] + stops[j + 1]["lat"]) / 2 for j in seg_from],
                [(stops[j]["lon"] + stops[j + 1]["lon"]) / 2 for j in seg_from],
                np.full(len(seg_from), SERVICE_CLASS_CODES.get(service_class or "", -1)),
                np.full(len(seg_from), delay),
            ]
        ).astype(float)
        # Each segment gets the hour the bus will reach it. That depends on the predictions
        # themselves, so predict once with the timetable's clock, then again with the model's
        # own if that moved any segment into another hour (rare: at most twice, in one batch).
        seg_s = ref
        for _ in range(2):
            offsets = np.concatenate(([0.0], np.cumsum(seg_s * remaining)[:-1]))
            local = [(now + timedelta(seconds=float(o))).astimezone(IST) for o in offsets]
            hours = np.array([t.hour for t in local], dtype=float)
            days = np.array([day_type(t.isoweekday()) for t in local], dtype=float)
            if (
                seg_s is not ref
                and np.array_equal(hours, base[:, 2])
                and np.array_equal(days, base[:, 3])
            ):
                break
            base[:, 2], base[:, 3] = hours, days
            out = _predict(model, base)
            seg_s = out * ref if model.target == "ratio" else out
    eta = np.cumsum(seg_s * remaining)
    timetable = np.cumsum(sched * remaining)
    return [
        StopEta(
            stop_sequence=int(stops[j + 1]["stop_sequence"]),
            stop_id=str(stops[j + 1]["stop_id"]),
            stop_name=str(stops[j + 1]["stop_name"]),
            stop_name_kn=stops[j + 1]["stop_name_kn"],
            distance_m=round(float(dist[j + 1] - bus_d), 1),
            eta_s=round(float(max(eta[i], 0.0)), 1),
            timetable_s=round(float(timetable[i]), 1),
        )
        for i, j in enumerate(seg_from)
    ]


def _predict(model: LoadedModel, x: np.ndarray) -> np.ndarray:
    # inplace_predict skips building a DMatrix: about 1 ms for a request's few segments.
    return np.asarray(model.booster.inplace_predict(x), dtype=float)
