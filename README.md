# Namma Transit Pulse

> Real-time lakehouse pipeline and live operations dashboard for Bengaluru's BMTC bus network.

Kafka, Spark Structured Streaming and Delta Lake (medallion architecture) on 5,000+ BMTC routes,
detecting bus bunching and corridor congestion in real time, orchestrated by Airflow, deployed on
AWS with Terraform and shown on a deck.gl live map.

> **Status:** work in progress. Done: local stack, GTFS batch pipeline, GPS simulator,
> streaming job with live alerts. Next: the API, then the UI.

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
```

Or all four at once: `make live`. Spark UI (streaming tab): http://localhost:4040

| Command | What it does |
|---|---|
| `make up-lite` | Same stack with Redpanda instead of Kafka (less RAM) |
| `make up-airflow` | Adds Airflow on http://localhost:8081 |
| `make up-ui` | Adds Kafka UI on http://localhost:8080 |
| `make batch` | Re-run bronze -> silver -> gold (idempotent) |
| `make simulate-dry` | Print a few simulated GPS positions as JSON (no Kafka) |
| `make venv && make test` | Local Python 3.11 env and the test suite (needs Java 17+) |
| `make lint` | ruff + mypy (strict) |
| `make down` | Stop everything, keep data |

MinIO console: http://localhost:9001 (credentials in `.env`).

## What is in the lakehouse so far

| Layer | Tables |
|---|---|
| Bronze | `gtfs_<file>` for every GTFS file, all strings, plus `_feed_version`, `_ingested_at` |
| Silver | `routes`, `stops` (with Kannada `stop_name_kn`), `trips`, `calendar`, `stop_times` (seconds since service-day start, handles times past 24:00), `shapes`, `shape_lines` (WKT + length) |
| Gold | `trip_stats`, `route_summary`, `stop_service_frequency`, `congestion_5min` |
| Streaming | `bronze.vehicle_positions` (raw Kafka), `silver.vehicle_positions` (validated, map-matched, schedule deviation, H3 cell), `silver.vehicle_positions_rejects` |
| Postgres | `serving.live_vehicles`, `serving.live_alerts` (bunching, stall, congestion), `serving.pipeline_runs` |

On the current feed (version 20261204): 5,005 routes, 10,171 stops, 67,343 trips,
2.13 M stop times and 4.25 M shape points.

## Design decisions (short version; ADRs in `docs/decisions/`)

- **Simulated GPS.** BMTC's live GPS feed is not public, so a simulator drives buses along real
  GTFS shapes and timetables and emits GTFS-Realtime VehiclePosition-shaped JSON. A real feed can
  replace it with no downstream changes.
- **Delta Lake + medallion layers.** Bronze is the replayable raw record; silver holds every
  parsing rule once; gold holds small marts for the API.
- **Idempotent jobs.** Bronze replaces one `_feed_version` partition, silver dimensions use Delta
  MERGE, large facts and gold marts use atomic overwrites. Re-running never duplicates rows.
- **MinIO community build.** MinIO stopped publishing Docker images in 2025, so the stack uses
  the `pgsty/minio` drop-in build of the same server.

## Honest framing

The GTFS feed is unofficial (scraped from the Namma BMTC app by Vonter) and the GPS data is
simulated. Neither is presented as official BMTC data.

## Data attribution

- BMTC GTFS: [Vonter/bmtc-gtfs](https://github.com/Vonter/bmtc-gtfs)
- Map data: © OpenStreetMap contributors
- Weather: [Open-Meteo](https://open-meteo.com/)
