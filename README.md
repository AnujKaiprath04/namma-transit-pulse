# Namma Transit Pulse

[![ci](https://github.com/AnujKaiprath04/namma-transit-pulse/actions/workflows/ci.yml/badge.svg)](https://github.com/AnujKaiprath04/namma-transit-pulse/actions/workflows/ci.yml)

> Real-time lakehouse pipeline and live operations dashboard for Bengaluru's BMTC bus network.

Kafka, Spark Structured Streaming and Delta Lake (medallion architecture) on 5,000+ BMTC routes,
detecting bus bunching and corridor congestion in real time, orchestrated by Airflow, deployed on
AWS with Terraform and shown on a deck.gl live map.

> **Status:** work in progress. Done: local stack, GTFS batch pipeline, GPS simulator,
> streaming job with live alerts, FastAPI (REST + WebSocket + what-if controls), the
> dashboard (live map plus six pages), Airflow DAGs, Great Expectations checks and the
> Terraform deploy to AWS. Next: screenshots, a demo GIF and the docs pass.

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

Requirements: Docker with Compose v2, GNU Make, about 8 GB of free RAM (16 GB laptop is fine).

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
| `make batch` | Re-run bronze -> silver -> gold (idempotent) |
| `make simulate-dry` | Print a few simulated GPS positions as JSON (no Kafka) |
| `make serve` | Rebuild performance marts from live GPS, then re-export to Postgres |
| `make api-local` | Run the API from the venv with auto-reload |
| `make web-dev` | Run the dashboard with hot reload (Node 22) |
| `make web-check` | Dashboard lint, type check, tests and production build |
| `make api-types` | Regenerate `api/openapi.json` and the dashboard's TypeScript types |
| `make test-dags` | Airflow DAG integrity tests (own venv with the image's Airflow) |
| `make venv && make test` | Local Python 3.11 env and the test suite (needs Java 17+; API tests use the compose Postgres) |
| `make lint` | ruff + mypy (strict) |
| `make down` | Stop everything, keep data |

MinIO console: http://localhost:9001 (credentials in `.env`).

## Deploy to AWS

```bash
make tf-init && make tf-apply   # your own AWS credentials; prints the dashboard URL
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
| Gold | `trip_stats`, `route_summary`, `stop_service_frequency`, `congestion_5min` |
| Streaming | `bronze.vehicle_positions` (raw Kafka), `silver.vehicle_positions` (validated, map-matched, schedule deviation, H3 cell), `silver.vehicle_positions_rejects` |
| Gold (from GPS) | `corridor_speed_hourly` (H3 x hour x weekday), `headway_regularity` (CoV, bunching rate), `route_stop_delay` |
| Weather | `bronze.weather_raw` (each Open-Meteo response), `silver.weather_hourly` (one row per IST hour, MERGEd) |
| Quality | 13 Great Expectations suites over silver and gold; results in `serving.pipeline_runs` ([spark/quality](spark/quality/README.md)) |
| Postgres | live: `live_vehicles`, `live_alerts`, `pipeline_runs`; exported: `routes`, `route_variants`, `route_stops`, `shapes`, `stops` and the three performance marts |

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
| Live Map | 300+ simulated buses gliding along their routes, coloured by delay; alerts pulse where they happen; click a bus for its next stop (English and Kannada), delay, speed and load; route search; H3 congestion layer; what-if panel (rain, breakdown, speed-up) |
| Corridors | Speed on five arterials by hour and weekday, and per H3 hexagon on a map |
| Route Health | Headway and its variation by hour, bunching timeline, live delay distribution, delay at each stop |
| Network | Route lengths, service classes, busiest stops and a stop-frequency map from the timetable |
| Alerts | Every bunching, stall and congestion alert with filters; click to fly the live map there |
| Pipeline | Component status, stream micro-batch timings, table freshness and job runs |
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
- **MinIO community build.** MinIO stopped publishing Docker images in 2025, so the stack uses
  the `pgsty/minio` drop-in build of the same server.

## Honest framing

The GTFS feed is unofficial (scraped from the Namma BMTC app by Vonter) and the GPS data is
simulated. Neither is presented as official BMTC data.

## Data attribution

- BMTC GTFS: [Vonter/bmtc-gtfs](https://github.com/Vonter/bmtc-gtfs)
- Map data: © OpenStreetMap contributors; basemap © CARTO
- Weather: [Open-Meteo](https://open-meteo.com/)
