-- Ward coverage: BBMP wards (2010 map, Census 2011 population) with bus stop coverage.
-- Written by jobs.export_serving from gold.ward_coverage + silver.wards. Applied by
-- `make db-migrate` (idempotent).

CREATE TABLE IF NOT EXISTS serving.ward_coverage (
    ward_no               INTEGER PRIMARY KEY,
    ward_name             TEXT             NOT NULL,
    assembly_constituency TEXT,
    population            INTEGER          NOT NULL,  -- Census 2011
    area_sq_km            DOUBLE PRECISION NOT NULL,
    population_per_sq_km  DOUBLE PRECISION NOT NULL,
    stops                 INTEGER          NOT NULL,
    weekday_departures    INTEGER          NOT NULL,
    routes_serving        INTEGER          NOT NULL,
    stops_per_10k         DOUBLE PRECISION NOT NULL,
    departures_per_1k     DOUBLE PRECISION NOT NULL,
    stops_per_sq_km       DOUBLE PRECISION NOT NULL,
    walk_access_pct       DOUBLE PRECISION NOT NULL,  -- share of area within 400 m of a stop
    coverage_rank         INTEGER          NOT NULL,  -- 1 = fewest stops per resident
    centroid_lat          DOUBLE PRECISION NOT NULL,
    centroid_lon          DOUBLE PRECISION NOT NULL,
    geometry              JSONB            NOT NULL   -- GeoJSON MultiPolygon, simplified to 20 m
);
