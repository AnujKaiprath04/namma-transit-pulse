# ADR 0006: Serving layer and API

**Status:** accepted (2026-12-12)

## Postgres copies, not queries on the lake

The dashboard asks small questions often ("buses in this viewport", "stops near me", "route
500-D"). Reading Delta files per request would take seconds and need a Spark or DuckDB process
inside the API. Instead, Spark writes small, query-shaped copies into Postgres:

| Writer | Tables | How |
|---|---|---|
| Streaming job (every micro-batch) | `live_vehicles`, `live_alerts`, `pipeline_runs` | Upserts keyed by vehicle / deterministic alert id |
| `jobs.export_serving` (batch) | `routes`, `route_variants`, `route_stops`, `shapes`, `stops`, `corridor_speed_hourly`, `headway_regularity`, `route_stop_delay` | `DELETE` + `COPY` per table in one transaction |

Each export table is replaced inside a single transaction, so the API keeps reading the
previous version until the new one commits: re-running is idempotent and never shows a
half-loaded table. The schema lives in `infra/postgres/init/` (applied on a fresh volume, and
by `make db-migrate` on an existing one); the export job refuses to run without it rather
than creating tables of its own, so there is one definition of each table.

Shapes are simplified with Ramer-Douglas-Peucker at 5 m before export (about 500 points per
shape down to about 135): the line looks the same at street zoom and the route payload drops
from ~22 KB to ~6 KB gzipped.

## Performance marts (`jobs.gold_performance`)

Computed in batch from `silver.vehicle_positions` over the last 7 days, overwritten each run:

- **corridor_speed_hourly**: H3 cell x hour x weekday, average and median speed. Rows near a
  stop are excluded (dwell time is not road speed).
- **headway_regularity**: per route, direction and hour, from the time each trip crosses the
  midpoint of its shape. CoV = std / mean of headways; bunching rate = share of headways under
  a quarter of the hour's mean. A trip first seen already past the midpoint (the feed started
  mid-trip) is not a crossing, so it is ignored; counting it produced fake zero headways.
- **route_stop_delay**: average and p90 schedule deviation by stop sequence.

Time zone: the Spark session runs in `Asia/Kolkata`, so `hour()`, `to_date()` and
`dayofweek()` already answer in IST. Wrapping timestamps in `from_utc_timestamp` again would
shift them by 5h30m (this bug was found and fixed in the streaming job's date partitions too).

## API shape

- **FastAPI + Pydantic v2**: every response is a model, so `/docs` documents each field and
  the UI can generate TypeScript types from the OpenAPI schema.
- **Async psycopg pool**: each endpoint is one indexed query; the pool keeps connections warm
  and never blocks the event loop that also serves WebSockets.
- **Route search** compares route numbers with punctuation removed (`500d`, `500 D` and
  `500-D` all find 500-D first), plus a substring match on the long name.
- **Nearby stops**: a bounding-box prefilter on the `(lat, lon)` index, then exact haversine
  distance. 10k stops do not justify PostGIS.
- **Corridors**: five named arterials as hand-picked waypoints (approximate), sampled every
  150 m and turned into the H3 res-8 cells they cross. Corridor speed = observation-weighted
  mean over those cells.

## WebSocket `/ws/live`

One broadcaster task per API process, not one query loop per socket: a tick costs two small
queries whether 1 or 500 browsers watch. A new client gets a full snapshot, then every ~2 s
an `update` with only the buses whose GPS timestamp changed, the ids that disappeared, and new
or updated alerts (keyed by `alert_id`, so the client upserts). Diffing by vehicle instead of
an `updated_at > cursor` query avoids missing rows from transactions that commit late.

## What-if controls

`PUT /whatif/rain|speedup|paused`, `POST /whatif/breakdown|reset` produce to the compacted
topic `bmtc.sim_control` that the simulator already follows. The API tails the same topic in a
background thread, so `GET /whatif` (and every WebSocket frame) shows the controls in force,
even after a restart. `API_WHATIF_ENABLED=false` turns the write endpoints off for a public
deployment.

## Testing

API tests run against a real Postgres (CI starts a service container): they create a
throwaway database, apply the init SQL, load a tiny network, and exercise every endpoint and
the WebSocket. Mocking the database would test nothing that matters, since the endpoints are
SQL.
