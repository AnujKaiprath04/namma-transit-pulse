-- Static network and batch marts for the API, refreshed by jobs.export_serving
-- (DELETE + COPY per table in one transaction). Safe to re-run: `make db-migrate`.

-- Trigram indexes make the route/stop search box fast for substrings like '500d' or 'silk'.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS serving.routes (
    route_id                 TEXT PRIMARY KEY,
    route_short_name         TEXT NOT NULL,
    route_long_name          TEXT,
    service_class            TEXT,
    has_mobile_ticketing     BOOLEAN,
    stops_count              INTEGER,
    length_km                DOUBLE PRECISION,
    trips_per_weekday        INTEGER,
    avg_trips_per_day        DOUBLE PRECISION,
    first_departure          TEXT,
    last_departure           TEXT,
    avg_scheduled_speed_kmph DOUBLE PRECISION,
    avg_trip_duration_min    DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS routes_short_name_trgm ON serving.routes
    USING gin (route_short_name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS routes_long_name_trgm ON serving.routes
    USING gin (route_long_name gin_trgm_ops);

CREATE TABLE IF NOT EXISTS serving.route_variants (
    route_id      TEXT NOT NULL,
    direction_id  SMALLINT NOT NULL,
    shape_id      TEXT NOT NULL,
    trip_headsign TEXT,
    trips         INTEGER,
    PRIMARY KEY (route_id, direction_id)
);

CREATE TABLE IF NOT EXISTS serving.route_stops (
    route_id      TEXT NOT NULL,
    direction_id  SMALLINT NOT NULL,
    stop_sequence INTEGER NOT NULL,
    stop_id       TEXT NOT NULL,
    dist_m        DOUBLE PRECISION,
    PRIMARY KEY (route_id, direction_id, stop_sequence)
);

CREATE TABLE IF NOT EXISTS serving.shapes (
    shape_id TEXT PRIMARY KEY,
    length_m DOUBLE PRECISION,
    coords   JSONB NOT NULL  -- [[lon, lat], ...], simplified to ~5 m
);

CREATE TABLE IF NOT EXISTS serving.stops (
    stop_id            TEXT PRIMARY KEY,
    stop_code          TEXT,
    stop_name          TEXT NOT NULL,
    stop_name_kn       TEXT,
    lat                DOUBLE PRECISION NOT NULL,
    lon                DOUBLE PRECISION NOT NULL,
    weekday_departures INTEGER NOT NULL DEFAULT 0,
    routes_serving     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS stops_lat_lon_idx ON serving.stops (lat, lon);
CREATE INDEX IF NOT EXISTS stops_name_trgm ON serving.stops USING gin (stop_name gin_trgm_ops);

CREATE TABLE IF NOT EXISTS serving.corridor_speed_hourly (
    h3_cell           TEXT NOT NULL,
    hour              SMALLINT NOT NULL,
    weekday           SMALLINT NOT NULL,
    avg_speed_kmph    DOUBLE PRECISION,
    median_speed_kmph DOUBLE PRECISION,
    observations      INTEGER,
    vehicles          INTEGER,
    PRIMARY KEY (h3_cell, hour, weekday)
);

CREATE TABLE IF NOT EXISTS serving.headway_regularity (
    route_id       TEXT NOT NULL,
    direction_id   SMALLINT NOT NULL,
    hour           SMALLINT NOT NULL,
    headways       INTEGER,
    mean_headway_s DOUBLE PRECISION,
    headway_cov    DOUBLE PRECISION,
    bunching_rate  DOUBLE PRECISION,
    PRIMARY KEY (route_id, direction_id, hour)
);

CREATE TABLE IF NOT EXISTS serving.route_stop_delay (
    route_id      TEXT NOT NULL,
    direction_id  SMALLINT NOT NULL,
    stop_sequence INTEGER NOT NULL,
    avg_delay_s   DOUBLE PRECISION,
    p90_delay_s   DOUBLE PRECISION,
    observations  INTEGER,
    PRIMARY KEY (route_id, direction_id, stop_sequence)
);
