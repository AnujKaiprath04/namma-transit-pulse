-- ETA model registry and the timetable offsets the model needs at request time.
-- Applied by `make db-migrate` (idempotent).

CREATE TABLE IF NOT EXISTS serving.ml_models (
    model_name  TEXT        NOT NULL,
    version     TEXT        NOT NULL,
    trained_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    features    JSONB       NOT NULL,  -- ordered feature names; the API refuses a mismatch
    metrics     JSONB       NOT NULL,  -- test-set report vs baselines (see jobs.train_eta)
    model       BYTEA       NOT NULL,  -- XGBoost booster, JSON format
    PRIMARY KEY (model_name, version)
);
CREATE INDEX IF NOT EXISTS ml_models_latest_idx ON serving.ml_models (model_name, trained_at DESC);

-- Seconds from the representative trip's first stop: segment timetable times for ETAs.
ALTER TABLE serving.route_stops ADD COLUMN IF NOT EXISTS sched_offset_s INTEGER;
