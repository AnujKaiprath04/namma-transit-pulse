# Data dictionary

Every table in the lake and the serving database, by layer. Lake tables live under
`LAKE_ROOT/<layer>/<table>`; times are IST (the Spark session time zone).

## Silver

| Table | Key | Notes |
|---|---|---|
| routes | route_id | `has_mobile_ticketing`, `service_types` (array), `service_class` parsed from `route_desc` |
| stops | stop_id | `stop_name_kn` from translations.txt; `in_bengaluru_bbox` flag (lat 12.7-13.3, lon 77.3-77.9) |
| trips | trip_id | `direction_id` int |
| calendar | service_id | weekday booleans, `days_per_week` |
| stop_times | trip_id, stop_sequence | `arrival_s`, `departure_s` = seconds since service-day start (can exceed 86,400); `shape_dist_m` in metres |
| shapes | shape_id, shape_pt_sequence | `lat`, `lon`, `shape_dist_m` |
| shape_lines | shape_id | `n_points`, `length_m` (haversine), `shape_dist_max_m`, `wkt` LineString |

## Gold

| Table | Grain | Columns |
|---|---|---|
| trip_stats | trip | `n_stops`, `start_s`, `end_s`, `duration_s`, `distance_m`, `scheduled_speed_kmph` |
| route_summary | route | `stops_count`, `length_km` (primary shape, averaged over directions), `trips_per_weekday` (Wednesday service), `avg_trips_per_day`, `first_departure`, `last_departure`, `avg_scheduled_speed_kmph` (timetables implying > 80 km/h excluded), `avg_trip_duration_min` |
| stop_service_frequency | stop x day_type x hour | `departures`, `routes_serving`, names (EN + KN), coordinates. Day types: weekday (Wednesday), saturday, sunday. Hours past 24:00 wrap to 0-23 |
| ward_coverage | BBMP ward (198, 2010 map) | `population` (Census 2011), `area_sq_km`, `population_per_sq_km`, `stops` (stops with weekday service inside the ward), `weekday_departures`, `routes_serving`, `stops_per_10k`, `departures_per_1k`, `stops_per_sq_km`, `walk_access_pct` (share of the ward within 400 m straight line of a served stop), `coverage_rank` (1 = fewest stops per resident), centroid. See [ADR 0011](decisions/0011-ward-coverage.md) |

## Metro (`make metro`, Airflow `gtfs_refresh` weekly)

| Table | Grain | Columns |
|---|---|---|
| bronze.metro_&lt;file&gt; | one row per row of that metro GTFS file, partitioned by `_feed_version` | every column as a string, `_ingested_at` |
| silver.metro_stations | station | `station_id` (key), `station_name`, `station_name_kn`, `lat`, `lon`, `lines` (array of route ids), `is_interchange`, `weekday_trains` (Wednesday departures, a trip's last stop excluded), `peak_trains_per_hour` (08:00-09:59, both directions), `first_train`, `last_train`, `entrances` (GeoJSON MultiPoint; the station point when OpenStreetMap has none) |
| silver.metro_lines | line | `route_id` (key), `line_name`, `route_long_name`, `color`, `weekday_trips`, `stations`, `length_km`, `coords` (the longest weekday shape, `[[lon, lat], ...]`) |
| gold.metro_station_access | station | the station columns plus `nearest_bus_stop_m` / `nearest_bus_stop` (straight line from the nearest entrance to the nearest served bus stop), `bus_stops_400m`, `bus_routes_400m` (by public route number), `feeder_routes_400m` / `feeder_routes` (BMTC Metro Feeder, MF-*), `bus_departures_400m` (weekday), `peak_bus_departures_per_hour`, `access_rank` (1 = fewest peak buses an hour). See [ADR 0012](decisions/0012-metro-first-last-mile.md) |

## Wards (`make wards`, Airflow `gtfs_refresh` weekly)

| Table | Grain | Columns |
|---|---|---|
| bronze.wards_raw | ward, per fetch | `ward_no`, `properties` (raw JSON), `geometry` (raw GeoJSON), `source_url`, `ingested_at` |
| silver.wards | ward | `ward_no` (key), `ward_name`, `assembly_constituency`, `population`, `area_sq_km`, `centroid_lat`, `centroid_lon`, `geometry` (GeoJSON MultiPolygon) |

## Streaming

| Table | Grain | Notes |
|---|---|---|
| bronze.vehicle_positions | Kafka record | `raw_json`, `topic`, `kafka_partition`, `kafka_offset`, `kafka_ts`; partitioned by `ingest_date` |
| silver.vehicle_positions | vehicle x timestamp | Message fields plus `event_ts`, `matched_trip`, `dist_along_shape_m`, `offset_m` (metres from the shape), `off_route` (> 150 m), `schedule_deviation_s` (+ = late), `near_stop` (within 50 m), `h3_cell` (res 8); partitioned by `event_date` (IST) |
| silver.vehicle_positions_rejects | rejected record | Same fields plus `reject_reason`: missing_vehicle_id, missing_position, outside_service_area, bad_speed, timestamp_in_future |
| gold.congestion_5min | H3 cell x 5-minute window | `avg_speed_kmph`, `vehicles` (approx. distinct), `observations` |

## Gold performance (batch over silver GPS, `make performance`)

| Table | Grain | Columns |
|---|---|---|
| gold.corridor_speed_hourly | H3 cell (res 8) x hour x weekday (1 = Monday) | `avg_speed_kmph`, `median_speed_kmph`, `observations`, `vehicles`; rows near a stop excluded |
| gold.headway_regularity | route x direction x hour | `headways`, `mean_headway_s`, `headway_cov` (std / mean), `bunching_rate` (share of headways < 0.25 x mean); measured at each trip's shape midpoint |
| gold.route_stop_delay | route x direction x stop sequence | `avg_delay_s`, `p90_delay_s`, `observations` |
| gold.segment_travel_times | bus x trip run x stop-to-stop segment (`make eta`) | `travel_s` (interpolated stop crossings from GPS), `entry_ts`, `from_seq`/`to_seq`, stop ids, and the ETA model's features: `seg_length_m`, `sched_s`, `hour`, `day_type` (0 Mon-Fri, 1 Sat, 2 Sun; `weekday` is kept for analysis), `seq_frac` (position along the trip), `mid_lat`, `mid_lon`, `service_class_code`, `entry_delay_s`; partitioned by `service_date` (ADR 0010) |

## Weather (`make weather`, Airflow `weather` hourly)

| Table | Grain | Columns |
|---|---|---|
| bronze.weather_raw | one Open-Meteo response per hour fetched | `fetch_hour` (key), `fetched_at`, `source_url`, `payload` (raw JSON) |
| silver.weather_hourly | IST hour | `ts` (key), `temperature_c`, `humidity_pct`, `precipitation_mm`, `rain_mm`, `weather_code`, `wind_kmph`, `is_forecast`, `fetched_at`; MERGEd, so a later fetch replaces a forecast with the observation |

## Quality (`make quality`)

Not a table of its own: each suite run writes one row to `serving.pipeline_runs` with job name
`quality.<layer>.<table>`, status, and the failed expectations in `details`. The 17 suites and
their rules are listed in [spark/quality/README.md](../spark/quality/README.md).

## Serving (Postgres)

| Table | Notes |
|---|---|
| serving.live_vehicles | Latest position per bus (upserted each batch); buses silent for 3 simulated minutes are removed |
| serving.live_alerts | `alert_type` bunching / stall / congestion, `severity` warning / critical, `details` JSON; kept 24 h |
| serving.pipeline_runs | One row per streaming micro-batch (`stream_positions.live`), batch job (`export_serving`), quality suite (`quality.<layer>.<table>`) or Airflow DAG run (`airflow.<dag_id>`): status (running / success / failed), rows, details JSON |
| serving.routes | Copy of gold.route_summary; trigram indexes for search |
| serving.route_variants | Most-used shape and headsign per route and direction |
| serving.route_stops | Ordered stops of one representative trip per variant, `dist_m` along the shape, `sched_offset_s` (timetabled seconds from the first stop) |
| serving.shapes | `coords` JSONB `[[lon, lat], ...]` simplified to 5 m, `length_m` |
| serving.stops | Stops with `stop_name_kn`, `weekday_departures`, `routes_serving` |
| serving.corridor_speed_hourly, headway_regularity, route_stop_delay | Copies of the gold performance marts |
| serving.ward_coverage | Copy of gold.ward_coverage plus `geometry` JSONB simplified to 20 m (about 190 KB for all wards) |
| serving.metro_lines | Copy of silver.metro_lines with `coords` JSONB simplified to 10 m |
| serving.metro_stations | Copy of gold.metro_station_access (`lines` as TEXT[]) |
| serving.ml_models | `model_name`, `version` (key), `trained_at`, `features` and `metrics` JSONB, `model` (XGBoost JSON bytes); written by `jobs.train_eta` only when the model beats the historical baseline; the API loads the newest version |
