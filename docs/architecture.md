# Architecture

How the pieces fit, what each one owns, and what happens when one fails. The short version
is the Mermaid diagram in the root README; the reasons behind each choice are in the ADRs
(`docs/decisions/`).

```mermaid
flowchart LR
    subgraph Sources
        GTFS[BMTC GTFS zip]
        WX[Open-Meteo]
        SIM[GPS simulator]
    end
    subgraph Lake[Delta Lake on MinIO / S3]
        B[(bronze)]
        S[(silver)]
        G[(gold)]
    end
    GTFS -->|download_gtfs, bronze_gtfs| B
    WX -->|weather_ingest| B
    B -->|silver_gtfs| S
    S -->|gold_network, gold_performance| G
    SIM -->|bmtc.vehicle_positions| K{{Kafka / Redpanda}}
    K --> ST[stream_positions<br/>3 streaming queries]
    ST --> B
    ST --> S
    ST --> G
    ST -->|bmtc.alerts| K
    ST --> PG[(Postgres serving)]
    G -->|export_serving| PG
    PG --> API[FastAPI]
    API -->|REST + WebSocket| WEB[Next.js dashboard]
    API -->|bmtc.sim_control| K
    K -->|what-if controls| SIM
    AF[Airflow] -.DockerOperator.-> GTFS
    AF -.-> G
    QC[Great Expectations] -.before every export.-> S
```

## Components

| Component | Code | Owns | Runs as |
|---|---|---|---|
| GTFS batch | `spark/jobs/{download_gtfs,bronze_gtfs,silver_gtfs,gold_network}.py` | The static network: routes, stops, trips, timetables, shapes | `make seed` / Airflow `gtfs_refresh` (weekly) |
| Simulator | `simulator/` | Synthetic GPS: buses driven along real shapes by the real timetable, with a delay model | Long-running container (`make simulate`) |
| Streaming | `spark/jobs/stream_positions.py`, `spark/common/live_logic.py` | Raw and clean GPS history, live bus state, alerts, 5-minute congestion | Long-running Spark driver (`make stream`) |
| Performance batch | `spark/jobs/gold_performance.py` | Corridor speeds, headway regularity, delay by stop, from GPS history | `make performance` / Airflow `performance` (nightly) |
| ETA model | `spark/jobs/{eta_features,train_eta}.py`, `api/app/eta.py` | Segment travel times from GPS; an XGBoost model of them, served as per-stop ETAs | `make eta` / Airflow `performance` (nightly) |
| Ward coverage | `spark/jobs/ward_coverage.py`, `spark/common/wards.py` | BBMP ward boundaries, Census 2011 population, stops and walk access per ward | `make wards` / Airflow `gtfs_refresh` (weekly) |
| Metro | `spark/jobs/metro_gtfs.py`, `spark/common/metro.py` | Namma Metro stations and lines, bus access per station | `make metro` / Airflow `gtfs_refresh` (weekly) |
| Quality | `spark/quality/suites.py`, `spark/jobs/quality_checks.py` | 17 expectation suites over silver and gold | Before every export; `make quality` |
| Export | `spark/jobs/export_serving.py` | Small, query-shaped copies of gold in Postgres | After every batch; `make export` |
| Weather | `spark/jobs/weather_ingest.py` | Hourly Bengaluru weather | Airflow `weather` (hourly) |
| API | `api/` | REST, WebSocket diffs, what-if commands | `make api` |
| Dashboard | `web/` | Seven pages; the live map animates buses between updates | `make web` |
| Orchestration | `airflow/dags/` | Schedules, retries, run history | `make up-airflow` (opt-in profile) |
| Infrastructure | `docker-compose.yml`, `infra/terraform/` | Local stack; the one-instance AWS deploy | `make up` / `make tf-apply` |

## The life of one GPS message

1. The simulator moves each bus one tick (default 10 simulated seconds) along its trip's shape.
   Position comes from the timetable plus the delay model (peak hours, rain, hotspot corridors,
   breakdowns), with GPS noise. It publishes a GTFS-Realtime-shaped JSON message to
   `bmtc.vehicle_positions`, keyed by `vehicle_id` so one bus always lands on one partition
   and stays in order.
2. `stream_positions` reads the topic with three independent queries, each with its own
   checkpoint:
   - **bronze**: the raw JSON plus Kafka partition, offset and timestamp, appended to
     `bronze.vehicle_positions` by the Delta sink (exactly once).
   - **live** (`foreachBatch`, every 10 s): parse and validate (service-area box, speed,
     future timestamps; failures go to `silver.vehicle_positions_rejects` with a reason),
     map-match onto the trip's shape, compute the schedule deviation, tag the H3 cell, then
     write `silver.vehicle_positions` (idempotent per batch id), upsert
     `serving.live_vehicles`, and raise bunching and stall alerts.
   - **congestion**: 5-minute tumbling windows per H3 cell with a 2-minute watermark; closed
     windows go to `gold.congestion_5min`, and slow cells become congestion alerts.
3. Alerts go to `serving.live_alerts` and to the `bmtc.alerts` topic.
4. The API polls `live_vehicles` and `live_alerts` every 2 s and pushes only the changed buses
   over one WebSocket per browser.
5. The dashboard keeps buses in a store outside React and interpolates each one towards its
   new position, so the map moves smoothly between 2-second updates.

End to end, a position reaches the map in about 10 to 15 seconds: the 10-second trigger
dominates.

## Alert rules

| Alert | Rule | Where |
|---|---|---|
| Bunching | Two buses of the same route and direction within 300 m along the shape, not at a terminal; 10-minute cooldown per pair | `live_logic.py` |
| Stall | Under 2 km/h for 5 minutes or more, away from a stop | `live_logic.py` |
| Congestion | 5-minute average under 8 km/h in an H3 cell with 3 or more buses | `stream_positions.py` |

## Batch flow and idempotency

`download_gtfs` -> `bronze_gtfs` -> `silver_gtfs` -> `gold_network`, then `quality_checks`
and `export_serving`. Each step reads only the previous layer, so any layer can be rebuilt
from the one before it, and re-running a step never duplicates rows:

| Layer | Write | Why it is safe to re-run |
|---|---|---|
| bronze GTFS | `replaceWhere _feed_version = X` | The same feed version replaces itself |
| silver dimensions | Delta `MERGE` on the natural key | Updates in place |
| silver facts, gold | Atomic overwrite | Readers see the old or the new version, never half |
| Postgres serving | `DELETE` + `COPY` in one transaction per table | Readers keep the old rows until the commit |
| streaming silver | Delta idempotent writes (`txnAppId` + batch id) | A replayed batch is skipped, not appended twice |

## Failure and recovery

| What fails | What happens |
|---|---|
| Stream driver crashes | Restart resumes from the checkpoints; Kafka keeps the backlog. Bronze is exactly once; silver and live state are idempotent per batch |
| Postgres down | The live query fails and restarts; the dashboard shows the last state and the Pipeline page shows the gap |
| A quality suite fails | The DAG stops before `export_serving`, so the API keeps serving yesterday's good data |
| Kafka down | The simulator retries; the stream waits; nothing is lost that was already produced |
| Bad GTFS feed | Bronze keeps every feed version, so silver can be rebuilt from the previous one |

## Deployment

| | Laptop | AWS (`infra/terraform`) |
|---|---|---|
| Lake | MinIO (`s3a://lakehouse`) | S3 bucket, versioned, encrypted, via the instance role |
| Broker | Kafka KRaft (or Redpanda with `lite`) | Redpanda in Compose (MSK Serverless module optional) |
| Compute | Docker Compose | Same Compose file on one EC2 instance, plus `docker-compose.aws.yml` |
| Entry point | `localhost:3000` and `:8000` | Caddy on 80/443: dashboard at `/`, API at `/api` |
| Catalog | none | Glue Data Catalog (Athena can query the Delta tables) |

## Scaling notes (what would change at real scale)

- **Spark**: `local[*]` today, and the live query map-matches each micro-batch in pandas on
  the driver, which is fine for a few hundred buses. At fleet scale that step would move to
  `applyInPandas` grouped by route, so executors share the work.
- **Kafka**: partitions keyed by vehicle; more partitions and consumers scale linearly.
  BMTC's fleet of over 6,000 buses at one message every 10 s is about 600 messages/s, well within one broker.
- **Postgres**: the live table holds one row per bus; history lives in the lake, not here.
- **Delta on S3**: one writer per table. Multiple clusters writing the same table would need
  the DynamoDB log store.
