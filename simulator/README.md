# GPS simulator (milestone 3)

Drives buses along real GTFS shapes on the real timetable, applies a delay model (peak hours,
rain, hotspot corridors, breakdowns) and publishes GTFS-Realtime VehiclePosition-shaped JSON to
Kafka topic `bmtc.vehicle_positions`, keyed by `vehicle_id`.

It will also consume the compacted `bmtc.sim_control` topic so the dashboard's what-if panel can
change rain, trigger breakdowns and set the speedup while it runs.
