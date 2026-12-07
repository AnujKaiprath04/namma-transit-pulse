-- Serving database for the API: latest live state plus copies of small gold marts.
-- Runs once, on the first start of an empty Postgres volume.

CREATE SCHEMA IF NOT EXISTS serving;

-- One row per active vehicle, upserted by the streaming job's foreachBatch.
CREATE TABLE IF NOT EXISTS serving.live_vehicles (
    vehicle_id              TEXT PRIMARY KEY,
    trip_id                 TEXT,
    route_id                TEXT,
    route_short_name        TEXT,
    direction_id            SMALLINT,
    lat                     DOUBLE PRECISION NOT NULL,
    lon                     DOUBLE PRECISION NOT NULL,
    bearing                 REAL,
    speed_kmph              REAL,
    current_stop_sequence   INTEGER,
    current_status          TEXT,
    occupancy_status        TEXT,
    schedule_deviation_s    INTEGER,
    dist_along_shape_m      DOUBLE PRECISION,
    h3_cell                 TEXT,
    event_ts                TIMESTAMPTZ NOT NULL,
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS live_vehicles_route_idx ON serving.live_vehicles (route_id, direction_id);
CREATE INDEX IF NOT EXISTS live_vehicles_event_ts_idx ON serving.live_vehicles (event_ts);

-- Alerts from the last 24 h (bunching, stall, congestion).
CREATE TABLE IF NOT EXISTS serving.live_alerts (
    alert_id        TEXT PRIMARY KEY,
    alert_type      TEXT NOT NULL CHECK (alert_type IN ('bunching', 'stall', 'congestion')),
    severity        TEXT NOT NULL DEFAULT 'warning',
    route_id        TEXT,
    vehicle_ids     TEXT[],
    lat             DOUBLE PRECISION,
    lon             DOUBLE PRECISION,
    details         JSONB NOT NULL DEFAULT '{}'::jsonb,
    event_ts        TIMESTAMPTZ NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS live_alerts_ts_idx ON serving.live_alerts (event_ts DESC);
CREATE INDEX IF NOT EXISTS live_alerts_type_idx ON serving.live_alerts (alert_type, event_ts DESC);

-- Run log for batch jobs and quality checks (feeds the Pipeline page).
CREATE TABLE IF NOT EXISTS serving.pipeline_runs (
    run_id          BIGSERIAL PRIMARY KEY,
    job_name        TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed')),
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ,
    rows_written    BIGINT,
    details         JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS pipeline_runs_job_idx ON serving.pipeline_runs (job_name, started_at DESC);
