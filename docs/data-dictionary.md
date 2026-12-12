# Data dictionary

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

## Streaming

| Table | Grain | Notes |
|---|---|---|
| bronze.vehicle_positions | Kafka record | `raw_json`, `topic`, `kafka_partition`, `kafka_offset`, `kafka_ts`; partitioned by `ingest_date` |
| silver.vehicle_positions | vehicle x timestamp | Message fields plus `event_ts`, `matched_trip`, `dist_along_shape_m`, `offset_m` (metres from the shape), `off_route` (> 150 m), `schedule_deviation_s` (+ = late), `near_stop` (within 50 m), `h3_cell` (res 8); partitioned by `event_date` (IST) |
| silver.vehicle_positions_rejects | rejected record | Same fields plus `reject_reason`: missing_vehicle_id, missing_position, outside_service_area, bad_speed, timestamp_in_future |
| gold.congestion_5min | H3 cell x 5-minute window | `avg_speed_kmph`, `vehicles` (approx. distinct), `observations` |

## Serving (Postgres)

| Table | Notes |
|---|---|
| serving.live_vehicles | Latest position per bus (upserted each batch); buses silent for 3 simulated minutes are removed |
| serving.live_alerts | `alert_type` bunching / stall / congestion, `severity` warning / critical, `details` JSON; kept 24 h |
| serving.pipeline_runs | One row per streaming micro-batch: input rows, rejects, alerts, duration, rows/s |
