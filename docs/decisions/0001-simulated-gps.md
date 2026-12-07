# ADR 0001: Simulate GPS instead of using a live feed

**Status:** accepted

BMTC buses report GPS about every 10 s, but that feed is not public, and the Bengaluru Last Mile
Challenge dataset is restricted to participants. We simulate vehicles along real GTFS shapes and
timetables and emit GTFS-Realtime VehiclePosition-shaped JSON, so a real feed could replace the
simulator without changing anything downstream. The README states clearly that GPS is simulated.
