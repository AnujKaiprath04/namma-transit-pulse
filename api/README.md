# API

FastAPI + Uvicorn, Pydantic v2, REST and WebSocket over the Postgres `serving.*` tables.
Design notes: [ADR 0006](../docs/decisions/0006-serving-layer-and-api.md).

```bash
make api          # in Docker: http://localhost:8000/docs
make api-local    # from the venv with auto-reload (needs `make up`)
```

The API needs data in Postgres: `make export` copies the network (and the performance marts,
once `make performance` has built them) from the lake; the streaming job fills the live tables.

## Endpoints

| Method | Path | Returns |
|---|---|---|
| GET | `/health` | Postgres, Kafka, last stream batch, last export (503 if Postgres is down) |
| GET | `/routes?search=&limit=` | Route search (`500d` finds 500-D) or the busiest routes |
| GET | `/routes/{route_id}` | Route, plus per direction: GeoJSON shape and ordered stops (EN + ಕನ್ನಡ) |
| GET | `/routes/{route_id}/headways` | Headway mean, CoV, bunching rate by hour; stop-by-stop delay |
| GET | `/stops/near?lat&lon&radius&limit` | Stops within `radius` m, nearest first |
| GET | `/vehicles/live?bbox=&route_id=` | Active buses; `bbox` = minLon,minLat,maxLon,maxLat |
| GET | `/vehicles/{vehicle_id}/eta?limit=` | Arrival estimates for the bus's next stops: XGBoost model if one is published, else the timetable |
| GET | `/models/eta` | The published ETA model's version, test-set scores against the baselines, feature importance (404 before `make eta`) |
| WS | `/ws/live` | Snapshot, then changed buses + removed ids + new alerts every ~2 s |
| GET | `/alerts?type&since&route_id&limit` | Alert history, newest first (`since` is simulated time) |
| GET | `/corridors` | Named corridors (ORR, Hosur Rd, Bellary Rd, Old Madras Rd, Mysore Rd) |
| GET | `/corridors/speed?hour&weekday&corridor&geometry` | H3 hexes with average speed |
| GET | `/corridors/{id}/heatmap` | Hour x weekday speed matrix for one corridor |
| GET | `/network/summary` | KPI strip: active buses, avg delay, on-time %, alerts in the last hour |
| GET | `/network/metro` | Namma Metro lines (geometry, colours) and every station with its bus access, weakest first, plus city-wide medians (404 before `make metro` and `make export`) |
| GET | `/network/wards` | GeoJSON FeatureCollection of BBMP wards with stops, departures and walk access per resident, plus city-wide medians (404 before `make wards` and `make export`) |
| GET | `/pipeline/status` | Latest run per job, stream batch history, table freshness, quality checks |
| GET | `/whatif` | Simulator controls in force |
| PUT | `/whatif/rain`, `/whatif/speedup`, `/whatif/paused` | Change a control |
| POST | `/whatif/breakdown`, `/whatif/reset` | Stall a bus (by id or route); clear rain and pause |

On time means between 1 minute early and 5 minutes late (`-60 <= deviation <= 300` s).

## WebSocket frames

```jsonc
{"type": "snapshot", "vehicles": [...], "alerts": [...], "conditions": {...}, "server_time": "..."}
{"type": "update", "vehicles": [/* changed only */], "removed": ["KA57F1234"],
 "alerts": [/* new or updated; upsert by alert_id */], "conditions": {...}, "server_time": "..."}
```

## Settings (`.env`)

`API_PORT`, `API_WS_INTERVAL_S` (2), `API_LIVE_MAX_AGE_S` (300; hide buses the stream stopped
refreshing, 0 = never), `API_WHATIF_ENABLED` (true), `API_CORS_ORIGINS`, plus the shared
`POSTGRES_*` and `KAFKA_*` variables.
