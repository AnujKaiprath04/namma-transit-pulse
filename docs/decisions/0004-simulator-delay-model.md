# ADR 0004: Simulator design (schedule clock, whole routes, control topic)

**Status:** accepted (2026-12-07)

**Schedule clock.** Each bus tracks the timetable moment it has reached and advances it at
`1 / slowdown` per simulated second. Position is two interpolations (time -> distance along
shape -> coordinates). This keeps buses on the real road, respects scheduled dwell, and makes
schedule deviation exact, with no physics model to tune.

**Factors are relative to the timetable.** BMTC timetables already assume typical traffic, so
the peak factor is a modest 1.15 and the rest of the day (0.95) and night (0.85) let late buses
recover. Hotspots add 1.5-1.9x inside small boxes around known choke points, rain adds 3 % per
mm/h up to 60 %. On a sample run, the median speed is about 19 km/h at the morning peak and
23 km/h mid-day, close to BMTC's scheduled average of about 23 km/h.

**Whole routes, not random trips.** With a 300-bus budget and ~4,000 buses running at peak, a
random sample leaves about one bus per route and bunching can never occur. Simulating every
running trip of a ranked set of routes keeps successive buses on the same road.

**Control through Kafka.** The what-if panel writes to a compacted `bmtc.sim_control` topic
(one key per control). The simulator replays it at start-up, so the latest settings survive a
restart, and no extra port or service is needed. Breakdown requests carry an id so a replayed
request is applied once.

**Trade-offs.** Buses do not interact (no queueing at stops, no overtaking rules), and
passenger load is a weighted random draw, not a model.
