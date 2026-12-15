# Data quality

Great Expectations 1.x suites for the lake, defined in [`suites.py`](suites.py) and run by
`jobs.quality_checks` (`make quality`, or the `quality` task in the Airflow DAGs).

| Layer | Suites | What they guard |
|---|---|---|
| Silver | routes, stops, trips, calendar, stop_times, shapes, shape_lines | Primary keys unique and not null, coordinates inside the service area, GTFS times within 30 h, departure after arrival, every trip's route and service and every stop time's stop and trip exist |
| Silver | vehicle_positions (newest 2 days) | No duplicate (vehicle, timestamp) after stream dedup, coordinates, speed, bearing and status values in range |
| Silver | metro_stations | Station ids unique, names and coordinates present and inside the service area, every station on 1-4 lines, 60-250 stations |
| Gold | metro_station_access | Station ids and ranks unique, nearest bus stop under 5 km, peak buses an hour in range, Metro Feeder routes never more than all routes |
| Gold | ward_coverage | Ward numbers unique, population and area positive, walk access 0-100 %, centroids inside the service area, 190-260 wards (a broken boundary file shows up as a count far off) |
| Gold | route_summary, stop_service_frequency, corridor_speed_hourly, headway_regularity, route_stop_delay, segment_travel_times | Mart keys unique, rates between 0 and 1, hours and weekdays valid, summaries point at real routes; segment travel times within an hour, segments at least 20 m, almost all under 15 min (a flood of outliers means the stop timing broke) |

**Critical** expectations (the default) fail the job, so a DAG stops before `export` and the API
keeps serving the last good tables. **Warning** expectations, such as Kannada names on at least
90% of stops or scheduled speeds between 5 and 60 km/h for 98% of routes, are recorded but never
block: the community feed has a few known oddities, and they should be visible, not fatal.

Each suite writes one `quality.<layer>.<table>` row to `serving.pipeline_runs`, with a summary
of every expectation in `details`. The dashboard's Pipeline page shows the latest one per suite.

```bash
make quality                                              # all suites, results recorded
docker compose run --rm spark python -m jobs.quality_checks --table silver.stops --no-record
```

Foreign keys use `UnexpectedRowsExpectation` with a `LEFT ANTI JOIN` against a temp view of the
parent table (`ref_<layer>_<table>`), which the job registers before validating.
