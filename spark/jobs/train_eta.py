"""Train the XGBoost segment travel-time model behind bus ETAs, and publish it for the API.

Why XGBoost on segments: travel time depends on interacting, non-linear things (hour x
corridor, peak delay that compounds along a route, service class), which gradient-boosted
trees learn from a few tens of thousands of rows in seconds, with no feature scaling and
with a model small enough (a few MB) to keep in Postgres.

Why a time-based split: the model will always predict the future from the past, so it is
tested that way. The last 20% of segments by time is the test set, never seen in training;
the 10% before it drives early stopping. Two baselines set the bar:

* timetable  - the scheduled segment time (what a passenger information display shows today)
* historical - mean observed time for that route, direction, segment and hour in training

The target is the ratio of real to timetabled travel time (segments the timetable gives zero
seconds use their length at the network's typical speed instead). Trees predicting a
multiplier generalise across short and long segments far better than trees predicting
seconds, which have to relearn every segment's length.

Metrics are reported per segment and for ETAs 1, 3, 5 and 10 stops ahead, where errors add
up and any bias compounds. A model that does not beat the historical baseline on the test
set is not published.

Usage:
    python -m jobs.train_eta [--min-rows 2000] [--no-publish]
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import psycopg
import xgboost as xgb
from psycopg.types.json import Jsonb

from common.config import Settings, load_settings
from common.delta_io import table_exists
from common.eta import FEATURES
from common.serving import dsn_from_env
from common.spark_session import get_spark

log = logging.getLogger("train_eta")

MODEL_NAME = "eta_segment"
TARGET = "travel_s"
HORIZONS = (1, 3, 5, 10)
PARAMS: dict[str, Any] = {
    # Squared error predicts the mean, which is what ETAs need: an ETA is a sum of segments,
    # and summing medians (what an absolute-error objective predicts) under-estimates it
    # because travel times are skewed to the slow side.
    "objective": "reg:squarederror",
    "tree_method": "hist",
    "max_depth": 9,
    "learning_rate": 0.05,
    "min_child_weight": 5,
    "subsample": 0.8,
    "colsample_bytree": 0.9,
    "seed": 42,
}
NUM_ROUNDS = 800
WEIGHT_POWER = 1.0
EARLY_STOPPING = 50
RUN_KEYS = ["vehicle_id", "trip_id", "service_date"]


def time_split(
    df: pd.DataFrame, test_frac: float = 0.2, valid_frac: float = 0.1
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Train / validation / test by entry time, so nothing from the future leaks backwards."""
    df = df.sort_values("entry_epoch_s").reset_index(drop=True)
    n = len(df)
    test_start = int(n * (1 - test_frac))
    valid_start = int(n * (1 - test_frac - valid_frac))
    return df.iloc[:valid_start], df.iloc[valid_start:test_start], df.iloc[test_start:]


def timetable_baseline(df: pd.DataFrame, fallback_kmph: float) -> np.ndarray:
    """Scheduled time; segments the timetable gives zero seconds get length / typical speed."""
    by_speed = df["seg_length_m"].to_numpy() / (fallback_kmph / 3.6)
    sched = df["sched_s"].to_numpy(dtype=float)
    return np.asarray(np.where(sched > 0, sched, by_speed), dtype=float)


def historical_baseline(train: pd.DataFrame, df: pd.DataFrame, fallback: np.ndarray) -> np.ndarray:
    """Mean training time per (route, direction, segment, hour), else per segment or timetable."""
    fine = train.groupby(["route_id", "direction_id", "from_seq", "hour"])[TARGET].mean()
    coarse = train.groupby(["route_id", "direction_id", "from_seq"])[TARGET].mean()
    keys_fine = pd.MultiIndex.from_frame(df[["route_id", "direction_id", "from_seq", "hour"]])
    keys_coarse = pd.MultiIndex.from_frame(df[["route_id", "direction_id", "from_seq"]])
    pred = fine.reindex(keys_fine).to_numpy()
    pred = np.where(np.isnan(pred), coarse.reindex(keys_coarse).to_numpy(), pred)
    return np.where(np.isnan(pred), fallback, pred)


def segment_metrics(actual: np.ndarray, pred: np.ndarray) -> dict[str, float]:
    err = np.abs(actual - pred)
    return {
        "mae_s": round(float(err.mean()), 1),
        "median_ae_s": round(float(np.median(err)), 1),
        "p90_ae_s": round(float(np.quantile(err, 0.9)), 1),
        "bias_s": round(float((pred - actual).mean()), 1),
    }


def horizon_windows(test: pd.DataFrame) -> pd.DataFrame:
    """Every ETA question the test set can answer: from stop k, how long to stop k + h?

    One row per segment per window. Features are frozen at the window's first stop (the
    bus's delay and the clock when the ETA is asked), exactly as the API sees them, so
    downstream segments do not get to use information from the future. Only chains of
    consecutive segments of one trip run count (no gaps in the trace).
    """
    test = test.reset_index(drop=True)
    rows: list[np.ndarray] = []
    origins: list[np.ndarray] = []
    ids: list[np.ndarray] = []
    hs: list[np.ndarray] = []
    window_id = 0
    for _, run in test.sort_values("from_seq").groupby(RUN_KEYS, sort=False):
        idx = run.index.to_numpy()
        consecutive = run["from_seq"].to_numpy()[1:] == run["to_seq"].to_numpy()[:-1]
        breaks = np.concatenate(([0], np.cumsum(~consecutive)))
        for b in np.unique(breaks):
            chain = idx[breaks == b]
            for h in HORIZONS:
                for i in range(len(chain) - h + 1):
                    rows.append(chain[i : i + h])
                    origins.append(np.full(h, chain[i]))
                    ids.append(np.full(h, window_id))
                    hs.append(np.full(h, h))
                    window_id += 1
    if not rows:
        return test.iloc[0:0].assign(window_id=[], horizon=[])
    row_idx, origin_idx = np.concatenate(rows), np.concatenate(origins)
    windows = test.loc[row_idx].reset_index(drop=True)
    windows["entry_delay_s"] = test["entry_delay_s"].to_numpy()[origin_idx]
    windows["hour"] = test["hour"].to_numpy()[origin_idx]
    windows["window_id"] = np.concatenate(ids)
    windows["horizon"] = np.concatenate(hs)
    return windows


def horizon_metrics(
    windows: pd.DataFrame, preds: dict[str, np.ndarray]
) -> dict[str, dict[str, float]]:
    """MAE of the summed segment predictions against the real time, per horizon."""
    frame = windows[["window_id", "horizon", TARGET]].assign(
        **{f"p_{k}": v for k, v in preds.items()}
    )
    sums = frame.groupby(["window_id", "horizon"]).sum(numeric_only=True).reset_index()
    out: dict[str, dict[str, float]] = {}
    for k in preds:
        err = (sums[f"p_{k}"] - sums[TARGET]).abs()
        out[k] = {
            f"mae_{h}_stops_s": round(float(err[sums["horizon"] == h].mean()), 1)
            for h in HORIZONS
            if (sums["horizon"] == h).any()
        }
    return out


def train(df: pd.DataFrame) -> tuple[xgb.Booster, dict[str, Any]]:
    """Fit on the training split and evaluate the model and both baselines on the test split."""
    train_df, valid_df, test_df = time_split(df)
    typical_kmph = float((train_df["seg_length_m"].sum() / train_df[TARGET].sum()) * 3.6)

    def matrix(frame: pd.DataFrame) -> xgb.DMatrix:
        # Target: travel time as a multiple of the timetable (see module docstring). With
        # weight ref ** WEIGHT_POWER: 2 makes the loss exactly squared error in seconds, 1
        # gives long segments less say, 0 treats every segment alike.
        ref = timetable_baseline(frame, typical_kmph)
        return xgb.DMatrix(
            frame[FEATURES],
            label=frame[TARGET].to_numpy() / ref,
            weight=ref**WEIGHT_POWER,
            feature_names=FEATURES,
        )

    dtrain, dvalid = matrix(train_df), matrix(valid_df)
    booster = xgb.train(
        PARAMS,
        dtrain,
        num_boost_round=NUM_ROUNDS,
        evals=[(dvalid, "valid")],
        early_stopping_rounds=EARLY_STOPPING,
        verbose_eval=False,
    )

    def model_pred(frame: pd.DataFrame) -> np.ndarray:
        dm = xgb.DMatrix(frame[FEATURES], feature_names=FEATURES)
        ratio = booster.predict(dm, iteration_range=(0, booster.best_iteration + 1))
        out: np.ndarray = np.asarray(ratio, dtype=float) * timetable_baseline(frame, typical_kmph)
        return out

    timetable = timetable_baseline(test_df, typical_kmph)
    preds = {
        "xgboost": model_pred(test_df),
        "historical": historical_baseline(train_df, test_df, timetable),
        "timetable": timetable,
    }
    actual = test_df[TARGET].to_numpy()
    seg = {k: segment_metrics(actual, v) for k, v in preds.items()}
    windows = horizon_windows(test_df)
    win_timetable = timetable_baseline(windows, typical_kmph)
    hor = horizon_metrics(
        windows,
        {
            "xgboost": model_pred(windows),
            "historical": historical_baseline(train_df, windows, win_timetable),
            "timetable": win_timetable,
        },
    )
    gain = {k: float(np.sum(v)) for k, v in booster.get_score(importance_type="gain").items()}
    total_gain = sum(gain.values()) or 1.0
    metrics: dict[str, Any] = {
        "rows": {"train": len(train_df), "valid": len(valid_df), "test": len(test_df)},
        "test_period": {
            "from": datetime.fromtimestamp(test_df["entry_epoch_s"].min(), UTC).isoformat(),
            "to": datetime.fromtimestamp(test_df["entry_epoch_s"].max(), UTC).isoformat(),
        },
        "target": "ratio",
        "best_iteration": int(booster.best_iteration),
        "segment": seg,
        "horizon": hor,
        "feature_importance": {f: round(gain.get(f, 0.0) / total_gain, 3) for f in FEATURES},
        "typical_speed_kmph": round(typical_kmph, 1),
    }
    return booster, metrics


def publish(
    dsn: str, version: str, booster: xgb.Booster, metrics: dict[str, Any], seconds: float
) -> None:
    """Store the model in Postgres (the API hot-reloads the newest version) and log the run."""
    raw = bytes(booster.save_raw(raw_format="ubj"))  # binary JSON: ~40 % smaller, faster to load
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO serving.ml_models (model_name, version, features, metrics, model) "
            "VALUES (%s, %s, %s, %s, %s)",
            (MODEL_NAME, version, Jsonb(FEATURES), Jsonb(metrics), raw),
        )
        cur.execute(
            "INSERT INTO serving.pipeline_runs "
            "(job_name, status, started_at, finished_at, rows_written, details) "
            "VALUES ('ml.train_eta', 'success', now() - make_interval(secs => %s), now(), %s, %s)",
            (
                seconds,
                metrics["rows"]["train"],
                Jsonb({"version": version, **metrics["segment"]["xgboost"]}),
            ),
        )


def run(
    settings: Settings, min_rows: int, do_publish: bool, out_dir: Path
) -> dict[str, Any] | None:
    """Load the segment mart, train, evaluate, and publish if the model beats the baselines."""
    started = time.monotonic()
    spark = get_spark("train_eta", settings)
    try:
        path = settings.table_path("gold", "segment_travel_times")
        if not table_exists(spark, path):
            log.warning("gold.segment_travel_times does not exist yet: run jobs.eta_features")
            return None
        df = spark.read.format("delta").load(path).toPandas()
    finally:
        spark.stop()
    if len(df) < min_rows:
        log.warning(
            "only %d segments (need %d): let the stream collect more GPS", len(df), min_rows
        )
        return None

    booster, metrics = train(df)
    version = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    seg = metrics["segment"]
    log.info(
        "test MAE per segment: xgboost %.1f s, historical %.1f s, timetable %.1f s",
        seg["xgboost"]["mae_s"],
        seg["historical"]["mae_s"],
        seg["timetable"]["mae_s"],
    )
    for name, hor in metrics["horizon"].items():
        log.info("%-10s %s", name, hor)

    out = out_dir / version
    out.mkdir(parents=True, exist_ok=True)
    booster.save_model(out / "model.ubj")
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2))
    log.info("saved %s", out)

    beats = seg["xgboost"]["mae_s"] < seg["historical"]["mae_s"]
    if not beats:
        log.warning("model does not beat the historical baseline: not published")
    elif do_publish:
        publish(dsn_from_env(), version, booster, metrics, time.monotonic() - started)
        log.info("published %s %s", MODEL_NAME, version)
    return metrics


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Train the XGBoost ETA model")
    parser.add_argument("--min-rows", type=int, default=2000, help="Skip training below this")
    parser.add_argument("--no-publish", action="store_true", help="Train and report only")
    # Relative to spark/ (the working directory locally and in the image): <repo>/data/models.
    parser.add_argument("--out", default="../data/models/eta", help="Where to save model files")
    args = parser.parse_args(argv)
    run(load_settings(), args.min_rows, not args.no_publish, Path(args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
