-- Namma Metro: lines and stations with bus access, for the Live Map overlay and the
-- first/last-mile card. Written by jobs.export_serving from silver.metro_lines and
-- gold.metro_station_access. Applied by `make db-migrate` (idempotent).

CREATE TABLE IF NOT EXISTS serving.metro_lines (
    route_id        TEXT PRIMARY KEY,
    line_name       TEXT             NOT NULL,  -- Purple, Green, Yellow, Pink
    route_long_name TEXT,
    color           TEXT,                       -- #RRGGBB from the feed
    weekday_trips   INTEGER          NOT NULL,
    stations        INTEGER          NOT NULL,
    length_km       DOUBLE PRECISION NOT NULL,
    coords          JSONB            NOT NULL   -- [[lon, lat], ...] simplified to 10 m
);

CREATE TABLE IF NOT EXISTS serving.metro_stations (
    station_id                   TEXT PRIMARY KEY,
    station_name                 TEXT             NOT NULL,
    station_name_kn              TEXT,
    lat                          DOUBLE PRECISION NOT NULL,
    lon                          DOUBLE PRECISION NOT NULL,
    lines                        TEXT[]           NOT NULL,  -- route_ids of serving lines
    is_interchange               BOOLEAN          NOT NULL,
    weekday_trains               INTEGER          NOT NULL,
    peak_trains_per_hour         DOUBLE PRECISION NOT NULL,  -- 08:00-09:59, both directions
    first_train                  TEXT,
    last_train                   TEXT,
    nearest_bus_stop_m           DOUBLE PRECISION,           -- from the nearest entrance
    nearest_bus_stop             TEXT,
    bus_stops_400m               INTEGER          NOT NULL,
    bus_routes_400m              INTEGER          NOT NULL,  -- by public route number
    feeder_routes_400m           INTEGER          NOT NULL,  -- BMTC Metro Feeder (MF-*) routes
    feeder_routes                TEXT,
    bus_departures_400m          INTEGER          NOT NULL,  -- weekday
    peak_bus_departures_per_hour DOUBLE PRECISION NOT NULL,
    access_rank                  INTEGER          NOT NULL   -- 1 = fewest peak buses an hour
);
