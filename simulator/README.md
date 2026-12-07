# GPS simulator

BMTC's live GPS feed is not public, so this service simulates it. It moves buses along the
**real** GTFS shapes on the **real** timetable, applies a delay model, and publishes
GTFS-Realtime VehiclePosition-shaped JSON to Kafka topic `bmtc.vehicle_positions`, keyed by
`vehicle_id`. A real GTFS-RT feed could replace it with no downstream changes.

```bash
make simulate                 # in Docker, after `make up` and `make seed`
make simulate-dry             # print 5 positions as JSON, no Kafka needed
make simulate-local ARGS="--routes 500-D,335-E --speedup 10 --start 08:30"
```

| Option | Env var | Default | Meaning |
|---|---|---|---|
| `--max-vehicles` | `SIM_MAX_VEHICLES` | 300 | Bus budget |
| `--speedup` | `SIM_SPEEDUP` | 1 | Simulated seconds per real second |
| `--routes` | `SIM_ROUTES` | auto | Route short names or ids to simulate first |
| `--start` | `SIM_START` | now | `HH:MM` (IST) or ISO time |
| `--rain` | | 0 | Rain in mm/h at start |
| `--seed` | `SIM_SEED` | 42 | Makes a run reproducible |

## How it works

- **Loader** (`gtfs_loader.py`): reads the extracted GTFS once into numpy arrays. The full
  feed (2.1 M stop times, 4.2 M shape points) loads in about 12 s.
- **Vehicle** (`vehicle.py`): each bus has a *schedule clock*. Position is
  `schedule clock -> distance along shape -> lat/lon`, both by interpolation, so buses stay on
  the road and the delay is simply `now - schedule clock`. Bearing comes from a 20 m look-ahead.
- **Delay model** (`delay_model.py`): peak hours (08:00-10:30, 17:00-20:30), hotspot boxes
  (Silk Board, Hebbal, KR Puram, Marathahalli, Tin Factory, Majestic, Hosur Road, ORR),
  rain, extra dwell at stops and rare 5-20 minute breakdowns. Seeded for reproducibility.
- **Engine** (`engine.py`): simulates *whole routes* (every running trip of the chosen routes)
  so consecutive buses share the road. Bunching is not scripted: it happens when a delayed
  bus is caught by the next one. Trips past midnight (`24:10:00`) are picked up from the
  previous service day.

## What-if controls

The simulator reads the compacted topic `bmtc.sim_control`. The API will write to it from the
dashboard's what-if panel; for now you can send controls by hand:

```bash
docker compose exec kafka /opt/kafka/bin/kafka-console-producer.sh \
  --bootstrap-server kafka:9092 --topic bmtc.sim_control \
  --property parse.key=true --property key.separator='|'
rain|{"rain_mm_per_h": 15}
speedup|{"speedup": 20}
paused|{"paused": true}
breakdown|{"id": "demo-1", "route_short_name": "500-D", "duration_s": 900}
```

## Message

```json
{"vehicle_id": "KA57F7289", "trip_id": "MoF7g71C:MevMklju", "route_id": "BMTC:044787879d92",
 "route_short_name": "238-V", "direction_id": 0, "lat": 12.968457, "lon": 77.500936,
 "bearing": 294.1, "speed_kmph": 18.4, "current_stop_sequence": 27,
 "current_status": "IN_TRANSIT_TO", "occupancy_status": "STANDING_ROOM_ONLY",
 "timestamp": 1796613310}
```
