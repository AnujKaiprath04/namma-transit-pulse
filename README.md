# Namma Transit Pulse

[![ci](https://github.com/AnujKaiprath04/namma-transit-pulse/actions/workflows/ci.yml/badge.svg)](https://github.com/AnujKaiprath04/namma-transit-pulse/actions/workflows/ci.yml)

> Real-time lakehouse pipeline and live operations dashboard for Bengaluru's BMTC bus network.

Kafka, Spark Structured Streaming and Delta Lake (medallion architecture) on 5,000+ BMTC routes,
detecting bus bunching and corridor congestion in real time, orchestrated by Airflow, deployed on
AWS with Terraform and shown on a deck.gl live map.

> **Honest framing:** the GPS positions are simulated (BMTC's live feed is not public) and the
> timetable is an unofficial GTFS feed. The pipeline is built so that a real GTFS-Realtime feed
> can replace the simulator without downstream changes ([below](#what-id-do-with-real-gtfs-rt)).

![Live map demo: 300 simulated buses moving on Bengaluru's roads, then route 500-D highlighted](docs/media/demo.gif)

| Live Map | Live Map, light mode |
|---|---|
| [![Live Map: 300+ simulated buses coloured by delay, with alert pulses](docs/media/live-map.png)](docs/media/live-map.png) | [![Live Map in light mode](docs/media/live-map-light.png)](docs/media/live-map-light.png) |
| **Corridors** | **Network** |
| [![Corridors: speed on the Outer Ring Road by hour and weekday, and per H3 hexagon](docs/media/corridors.png)](docs/media/corridors.png) | [![Network: stop frequency map and busiest stops from the timetable](docs/media/network.png)](docs/media/network.png) |
| **Route Health** | **Alerts** |
| [![Route Health: headways, bunching timeline and live delay for one route](docs/media/route-health.png)](docs/media/route-health.png) | [![Alerts: bunching, stall and congestion alerts over time and as a feed](docs/media/alerts.png)](docs/media/alerts.png) |
| **Pipeline** (with the ETA model's scores) | **About** |
| [![Pipeline: component health, stream micro-batch timings, table freshness and the ETA model against its baselines](docs/media/pipeline.png)](docs/media/pipeline.png) | [![About: architecture and credits inside the app](docs/media/about.png)](docs/media/about.png) |

**Network: coverage by ward.** Stops per 10,000 residents for each of the 198 BBMP wards, coloured by rank, with the least-served wards beside it.

[![Ward coverage: BBMP wards coloured by stops per resident, and the least served wards listed](docs/media/ward-coverage.png)](docs/media/ward-coverage.png)

| **Network: metro first and last mile** | **Live Map with the metro layer** |
|---|---|
| [![Metro stations coloured by buses an hour within 400 m at the morning peak, with the weakest bus links listed](docs/media/metro-access.png)](docs/media/metro-access.png) | [![Live Map with Namma Metro lines and stations drawn under the moving buses](docs/media/live-map-metro.png)](docs/media/live-map-metro.png) |

<p align="center"><a href="docs/media/phone-live-map.png"><img src="docs/media/phone-live-map.png" alt="Live Map on a phone, with a congestion alert toast" width="260"></a></p>

All screenshots come from `make screenshots`, which also records the live-map demo GIF
(`web/scripts/capture.mjs`).

## What it shows off

| Area | What is in it |
|---|---|
| Streaming | Kafka (KRaft) or Redpanda; Spark Structured Streaming with three queries on one source: exactly-once Delta bronze, a `foreachBatch` that map-matches GPS onto route shapes and raises bunching and stall alerts, and watermarked 5-minute H3 congestion windows |
| Lakehouse | Delta Lake bronze / silver / gold on MinIO or S3; idempotent jobs (`replaceWhere`, `MERGE`, atomic overwrite, `txnAppId`) |
| Batch | GTFS with times past 24:00, Kannada stop names, 2.1 M stop times; corridor speeds, headway regularity and per-stop delay from GPS history |
| Geospatial | Stops per resident for all 198 BBMP wards: vectorised point-in-polygon and a 400 m walk-access grid in numpy, no GIS install ([ADR 0011](docs/decisions/0011-ward-coverage.md)) |
| Multimodal | A second GTFS feed (Namma Metro) joined to the bus network: bus access from every metro station's nearest entrance, Metro Feeder routes, peak buses an hour ([ADR 0012](docs/decisions/0012-metro-first-last-mile.md)) |
| Quality | 17 Great Expectations suites over silver and gold, run before every export; results on the Pipeline page |
| Machine learning | XGBoost model of stop-to-stop travel times, trained nightly on segments timed from GPS, tested against timetable and historical baselines on a time-based split, published only when it wins, and served as live per-stop ETAs |
| Orchestration | Airflow DAGs running the Spark image through a locked-down Docker socket proxy |
| Serving | FastAPI over Postgres serving tables: REST, a diffing WebSocket, what-if controls that steer the simulator through Kafka |
| UI | Next.js, MapLibre + deck.gl live map of 300+ buses, ECharts; light and dark mode; phone layout |
| Infra | Docker Compose profiles for a 16 GB laptop; Terraform for AWS (S3, EC2, IAM, Glue, optional MSK) with offline plan tests; GitHub Actions CI |

## Architecture

```mermaid
flowchart LR
    GTFS[BMTC GTFS zip<br/>Vonter/bmtc-gtfs] --> B[(Bronze<br/>raw Delta)]
    WX[Open-Meteo] --> B
    B --> S[(Silver<br/>typed, clean)]
    S --> G[(Gold<br/>marts)]
    SIM[GPS simulator] -->|bmtc.vehicle_positions| K{{Kafka}}
    K --> SS[Spark Structured<br/>Streaming]
    SS --> B
    SS -->|bmtc.alerts| K
    SS --> PG[(Postgres<br/>live_* tables)]
    G --> PG
    PG --> API[FastAPI<br/>REST + WebSocket]
    API --> WEB[Next.js + deck.gl<br/>dashboard]
    AF[Airflow] -.schedules.-> B
```

## Quickstart

Requirements: Docker with Compose v2.24 or newer, GNU Make, about 8 GB of free RAM (a 16 GB
laptop is fine) and 10 GB of disk. Nothing else: every job runs in a container.

```bash
git clone https://github.com/AnujKaiprath04/namma-transit-pulse.git
cd namma-transit-pulse
make live      # everything below in one go; the first run builds images and downloads GTFS
```

Then open http://localhost:3000: buses start moving within a minute or two of the stream
starting. Step by step, the same thing is:

```bash
make up        # Kafka (KRaft), MinIO + lakehouse bucket, Postgres 16
make seed      # download the GTFS feed, then bronze -> silver -> gold (about 3 minutes)
make simulate  # 300 simulated buses streaming GPS positions into Kafka
make stream    # Spark Structured Streaming: Delta + Postgres live state + alerts
make export    # copy the network (routes, shapes, stops) into Postgres for the API
make api       # FastAPI: http://localhost:8000/docs
make web       # the dashboard: http://localhost:3000
```

Or all of it at once: `make live`. Spark UI (streaming tab): http://localhost:4040

| Command | What it does |
|---|---|
| `make up-lite` | Same stack with Redpanda instead of Kafka (less RAM) |
| `make up-airflow` | Adds Airflow on http://localhost:8081 (weekly GTFS refresh, nightly marts, hourly weather) |
| `make quality` | Run the Great Expectations suites on silver and gold |
| `make weather` | Ingest hourly Bengaluru weather from Open-Meteo |
| `make up-ui` | Adds Kafka UI on http://localhost:8080 |
| `make batch` | Re-run bronze -> silver -> gold, ward coverage and metro (idempotent) |
| `make wards` | Rebuild ward coverage only: BBMP ward boundaries and Census population against served stops |
| `make metro` | Rebuild the Namma Metro tables only: stations, lines and bus access per station |
| `make simulate-dry` | Print a few simulated GPS positions as JSON (no Kafka) |
| `make serve` | Rebuild performance marts from live GPS, then re-export to Postgres |
| `make eta` | Time stop-to-stop segments from GPS, train the XGBoost ETA model, publish it if it beats the baselines (needs a few simulated hours of GPS) |
| `make api-local` | Run the API from the venv with auto-reload |
| `make web-dev` | Run the dashboard with hot reload (Node 22) |
| `make web-check` | Dashboard lint, type check, tests and production build |
| `make api-types` | Regenerate `api/openapi.json` and the dashboard's TypeScript types |
| `make test-dags` | Airflow DAG integrity tests (own venv with the image's Airflow) |
| `make venv && make test` | Local Python 3.11 env and the test suite (needs Java 17+; API tests use the compose Postgres) |
| `make lint` | ruff + mypy (strict) |
| `make down` | Stop everything, keep data |

MinIO console: http://localhost:9001 (credentials in `.env`).

**If something is off:**
- *Map shows no buses:* `make ps` should list `simulator` and `stream` as running; the stream
  takes about a minute to start, then writes every 10 seconds (`make logs s=stream`).
- *Low on RAM:* use `make up-lite` (Redpanda instead of Kafka) and set `SIM_MAX_VEHICLES=150`
  in `.env`.
- *Port already in use:* every published port is a variable in `.env` (`API_PORT`,
  `WEB_PORT`, `POSTGRES_PORT`, ...).
- *Start over:* `make clean` deletes the volumes and the local lake (it asks first).

## Deploy to AWS

From the browser: create the bootstrap stack once, then run **Actions > Deploy to AWS** with
`plan`, `apply` and later `destroy`. GitHub signs in to AWS through OIDC, so no access keys
exist anywhere, and the instance terminates itself after `lifetime_hours` (6 by default) in
case the demo is forgotten. Setup: [infra/aws-bootstrap/README.md](infra/aws-bootstrap/README.md).

From a laptop with Terraform and your own AWS credentials:

```bash
make tf-init && make tf-apply   # prints the dashboard URL
make tf-destroy                 # when the screenshots are done
```

One EC2 instance runs this same Compose stack behind Caddy, with the lake in a versioned,
encrypted S3 bucket reached through the instance role (no access keys anywhere), a Glue
catalog for Athena, and an optional MSK Serverless module. Port 22 stays closed; shell access
is through SSM. Roughly USD 0.10/hour while it runs. Details:
[infra/terraform/README.md](infra/terraform/README.md). CI checks it with `terraform fmt`,
`validate` and offline plan tests against a mocked AWS provider (`make tf-check`).

## What is in the lakehouse so far

| Layer | Tables |
|---|---|
| Bronze | `gtfs_<file>` for every GTFS file, all strings, plus `_feed_version`, `_ingested_at` |
| Silver | `routes`, `stops` (with Kannada `stop_name_kn`), `trips`, `calendar`, `stop_times` (seconds since service-day start, handles times past 24:00), `shapes`, `shape_lines` (WKT + length) |
| Gold | `trip_stats`, `route_summary`, `stop_service_frequency`, `congestion_5min`, `ward_coverage` (stops, departures and walk access per resident, per BBMP ward) |
| Metro | `bronze.metro_<file>` (every metro GTFS file, by feed version), `silver.metro_stations` (EN + KN names, lines, entrances, trains), `silver.metro_lines`, `gold.metro_station_access` (bus access per station) |
| Wards | `bronze.wards_raw` (the boundary file as fetched), `silver.wards` (one row per ward, Census 2011 population, GeoJSON geometry) |
| Streaming | `bronze.vehicle_positions` (raw Kafka), `silver.vehicle_positions` (validated, map-matched, schedule deviation, H3 cell), `silver.vehicle_positions_rejects` |
| Gold (from GPS) | `corridor_speed_hourly` (H3 x hour x weekday), `headway_regularity` (CoV, bunching rate), `route_stop_delay`, `segment_travel_times` (ETA training set) |
| Weather | `bronze.weather_raw` (each Open-Meteo response), `silver.weather_hourly` (one row per IST hour, MERGEd) |
| Quality | 17 Great Expectations suites over silver and gold; results in `serving.pipeline_runs` ([spark/quality](spark/quality/README.md)) |
| Postgres | live: `live_vehicles`, `live_alerts`, `pipeline_runs`; exported: `routes`, `route_variants`, `route_stops`, `shapes`, `stops`, `ward_coverage` (simplified geometry), `metro_lines`, `metro_stations` and the three performance marts; `ml_models` (the published ETA model) |

## API

FastAPI over Postgres; endpoint list in [api/README.md](api/README.md), OpenAPI docs at
http://localhost:8000/docs. Highlights: route search that ignores punctuation (`500d` finds
500-D), route shapes as GeoJSON with Kannada stop names, corridor speed heatmaps, a WebSocket
that pushes only changed buses every ~2 s, and what-if endpoints (rain, breakdown, speed-up)
that steer the simulator through Kafka.

On the current feed (version 20261204): 5,005 routes, 10,171 stops, 67,343 trips,
2.13 M stop times and 4.25 M shape points.

## Dashboard

Next.js, MapLibre + deck.gl and ECharts; details in [web/README.md](web/README.md).

| Page | What it shows |
|---|---|
| Live Map | 300+ simulated buses gliding along their routes, coloured by delay; alerts pulse where they happen; click a bus for its next stop (English and Kannada), delay, speed, load and ETAs for its next stops; route search; H3 congestion layer; Namma Metro layer; what-if panel (rain, breakdown, speed-up) |
| Corridors | Speed on five arterials by hour and weekday, and per H3 hexagon on a map |
| Route Health | Headway and its variation by hour, bunching timeline, live delay distribution, delay at each stop |
| Network | Route lengths, service classes, busiest stops, a stop-frequency map, a ward map of stops per resident with the least-served wards, and bus access at every metro station with the weakest links |
| Alerts | Every bunching, stall and congestion alert with filters; click to fly the live map there |
| Pipeline | Component status, stream micro-batch timings, table freshness, job runs and the ETA model's scores against its baselines |
| About | Architecture, honest framing and credits |

## Design decisions (short version; ADRs in `docs/decisions/`)

- **Simulated GPS.** BMTC's live GPS feed is not public, so a simulator drives buses along real
  GTFS shapes and timetables and emits GTFS-Realtime VehiclePosition-shaped JSON. A real feed can
  replace it with no downstream changes.
- **Delta Lake + medallion layers.** Bronze is the replayable raw record; silver holds every
  parsing rule once; gold holds small marts for the API.
- **Idempotent jobs.** Bronze replaces one `_feed_version` partition, silver dimensions use Delta
  MERGE, large facts and gold marts use atomic overwrites. Re-running never duplicates rows.
- **Serving copies in Postgres.** The API never reads the lake per request: Spark keeps small,
  query-shaped tables in Postgres, replaced atomically, so every endpoint is one indexed query.
- **Dashboard reads one WebSocket.** Live buses and alerts arrive as diffs and are animated
  from a store outside React, so the map stays smooth with 300+ buses (ADR 0007).
- **Airflow starts containers, not Spark.** DAG tasks run the same Spark image as `make`
  through a Docker socket proxy; quality checks sit before every export, so bad data never
  reaches the API (ADR 0008, [airflow/README.md](airflow/README.md)).
- **Deploy the laptop stack, not a rewrite.** On AWS one EC2 instance runs the same Compose
  file; only the lake moves to S3, through the instance role. Cheap to run for a demo and
  destroy, with the managed path (MSK, Glue/Athena) shown where it matters (ADR 0009).
- **Deploy with no stored keys.** A manual workflow exchanges GitHub's OIDC token for a
  one-hour AWS role that only this repository's `aws` environment can assume; state lives in
  S3 and the instance ends itself after a set lifetime (ADR 0013).
- **ETAs from one segment model.** XGBoost predicts each stop-to-stop travel time as a
  multiple of the timetable; an ETA is the sum. It is tested on the most recent data against
  the timetable and a historical average, and only published when it beats both (ADR 0010).
- **MinIO community build.** MinIO stopped publishing Docker images in 2025, so the stack uses
  the `pgsty/minio` drop-in build of the same server.

## What I'd do with real GTFS-RT

The simulator already emits the fields of a GTFS-Realtime `VehiclePosition` (vehicle, trip,
route, position, bearing, speed, stop sequence, status, occupancy, timestamp) as JSON on
`bmtc.vehicle_positions`, so the change is at the edge of the system:

1. **An ingest service instead of the simulator.** Poll the feed's protobuf endpoint (usually
   every 10 to 30 seconds), decode `FeedMessage` with `gtfs-realtime-bindings`, and publish one
   message per entity keyed by `vehicle_id`. Keep the raw protobuf bytes in bronze too, so a
   parsing bug can be fixed by replaying.
2. **Turn on the checks the simulator does not need.** `STREAM_MAX_FUTURE_S=300` to reject
   clock-skewed devices. The existing (`vehicle_id`, `timestamp`) deduplication starts to
   matter, because pollers see the same position twice, and so does the 2-minute watermark,
   because real devices report late and in bursts.
3. **Match trips that are not announced.** Real feeds often omit or reuse `trip_id`. The
   map-matcher would fall back to matching the bus to the nearest shape of its route and the
   closest scheduled trip by time.
4. **Use `TripUpdates` and `Alerts` too.** Predicted arrivals give a second delay source to
   check the GPS-derived one against, and service alerts explain detours that today would show
   up as off-route buses.
5. **Measure the feed itself.** Freshness per vehicle, share of buses reporting, and update
   interval belong on the Pipeline page, because a real feed degrades silently.
6. **Replace simulated ground truth.** The delay model and the what-if panel go away; the
   performance marts and the ETA model become meaningful, because the delays are no longer
   ones the simulator invented. The ETA model would then be worth giving more inputs: rain from
   the weather table, events, and school holidays.

## Documentation

- [docs/architecture.md](docs/architecture.md): components, the life of one GPS message, alert
  rules, idempotency, failure and recovery, scaling notes
- [docs/data-dictionary.md](docs/data-dictionary.md): every table, its grain and columns
- [docs/decisions/](docs/decisions/README.md): nine ADRs, one per decision that shaped the
  project
- Per component: [simulator](simulator/README.md), [spark/quality](spark/quality/README.md),
  [api](api/README.md), [web](web/README.md), [airflow](airflow/README.md),
  [infra/terraform](infra/terraform/README.md)

## Honest framing

The GTFS feed is unofficial (scraped from the Namma BMTC app by Vonter) and the GPS data is
simulated. Neither is presented as official BMTC data.

## Data attribution

- BMTC GTFS: [Vonter/bmtc-gtfs](https://github.com/Vonter/bmtc-gtfs)
- Map data: © OpenStreetMap contributors; basemap © CARTO
- Weather: [Open-Meteo](https://open-meteo.com/)
- Namma Metro GTFS: [Vonter/bmrcl-gtfs](https://github.com/Vonter/bmrcl-gtfs), ODbL (unofficial, from BMRCL's published timetables)
- BBMP ward boundaries and Census 2011 ward population: [DataMeet Municipal_Spatial_Data](https://github.com/datameet/Municipal_Spatial_Data), CC BY-SA 2.5 India
