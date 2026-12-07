# ADR 0005: Streaming job design

**Status:** accepted (2026-12-07)

One Kafka source feeds three independent queries, each with its own checkpoint:

| Query | What it does | Why this way |
|---|---|---|
| `bronze_positions` | Raw JSON + Kafka metadata to `bronze.vehicle_positions` | Spark's Delta sink is exactly-once with a checkpoint; bronze stays a faithful replay log |
| `live_positions` | `foreachBatch`: validate, map-match, schedule deviation, silver GPS, Postgres live state, bunching and stall alerts | These rules need per-route geometry and per-bus memory; on a few thousand rows per batch, small pure pandas functions are simpler to test than Spark state APIs |
| `congestion_5min` | 5-minute tumbling window per H3 cell (res 8), watermark 2 min, append mode | Native windowed aggregation is what Structured Streaming does best; each window is emitted once after the watermark closes it |

**Exactly-once into Delta from `foreachBatch`.** Appends carry `txnAppId` + `txnVersion =
batch_id`, so a batch replayed after a crash is skipped by Delta. Postgres writes are upserts
and alert ids are deterministic hashes, so replays leave the same end state.

**Deduplication.** `dropDuplicatesWithinWatermark(vehicle_id, timestamp)` drops Kafka
redeliveries with bounded state (RocksDB state store).

**Validation box.** The spec's city box (lat 12.7-13.3, lon 77.3-77.9) excludes 575 real BMTC
stops on suburban routes, so GPS is validated against the network's service area (12.5-13.5,
77.0-78.1). Rejected rows go to `silver.vehicle_positions_rejects` with a reason.

**Future timestamps.** At 10x speed the simulator's clock runs ahead of the wall clock, so the
"timestamp in the future" check is off by default and enabled with `STREAM_MAX_FUTURE_S` for a
real feed.

**Alert rules.** Bunching: consecutive buses on the same route and direction within 300 m
along the shape, ignoring the first and last 300 m (terminal queues), one alert per pair per 10
minutes. Stall: below 2 km/h for over 5 minutes and more than 50 m from any stop, one alert
per episode, updated as it grows. Congestion: H3 cell average below 8 km/h with at least 3
buses in a 5-minute window.

**Measured locally** (300 buses at 10x, 4 shuffle partitions): about 3,000 positions per
10-second batch processed in 6-9 s. Faster speed-ups would need a longer trigger or the
map-matching moved into a pandas UDF on executors.
