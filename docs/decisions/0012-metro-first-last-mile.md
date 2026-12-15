# ADR 0012: Namma Metro and the bus first and last mile

**Status:** accepted (2026-12-15)

## Question

A metro trip in Bengaluru usually starts or ends on a bus. Which metro stations have frequent
buses at the door, and which leave riders walking or waiting? Answering that means bringing a
second feed into the lakehouse and joining it to the bus network.

## Data

[Vonter/bmrcl-gtfs](https://github.com/Vonter/bmrcl-gtfs) (ODbL), by the author of the bus
feed already in use. It is unofficial. Schedules are transcribed from the timetables BMRCL
publishes, which give only terminal times, so intermediate stop times are interpolated and
some short-loop trains are missing. Stations, entrances and line geometry come from
OpenStreetMap. In December 2026 it has 4 lines (Purple, Green, Yellow, Pink) and 88
stations. No official BMRCL GTFS could be downloaded publicly when this was built.
The job downloads `gtfs/bmrcl.zip` from raw.githubusercontent.com (override with
`METRO_GTFS_URL`, or pass `--from-file`).

## Design

- **Its own small job, not the bus bronze.** `jobs.metro_gtfs` lands every file as
  `bronze.metro_<file>`, partitioned by feed version like the bus bronze. The feed is about
  100 k stop times, so stations and lines are built in pandas in the driver
  (`common/metro.py`). Spark joins the 2 M bus stop times, but only for bus stops within the
  radius of some station.
- **Stations, not platforms.** Platforms map to their parent station. A station is listed once
  trains call at it, so a station listed before its line opens stays out.
- **"Weekday" is Wednesday service**, as everywhere else in the project. A trip's last stop is
  not a departure.
- **Distance from the nearest entrance.** Big stations have entrances hundreds of metres
  apart. Measuring from the platform centroid would put the bus stop at the far exit "close".
  81 of 88 stations have entrances in OpenStreetMap; the others use the station point.
- **400 m straight line**, the same five-minute walk as ward walk access (ADR 0011). Like
  there, straight-line distance is an upper bound on what is really walkable.
- **Routes by public number.** The bus feed lists depot variants ("MF-10 D24G-KDG") as their
  own route ids. A rider sees one route, so `bus_routes_400m` counts route numbers.
- **Metro Feeder routes** are BMTC routes numbered `MF-*`, which BMTC runs to connect
  stations. They are counted and listed separately.
- **Ranked by morning-peak buses an hour** (08:00-09:59, timetabled departures from stops
  within 400 m, both directions). The first version ranked by route count and then nearest
  stop. Every station has a served stop within 400 m (the median is 33 m), and route counts
  are inflated by routes that call once a day. So route counts did not separate stations,
  while frequency is what a rider waits on.

## What it shows

Every station has a bus stop within a short walk; the median walk is 33 m. The real gaps are in
frequency. Hoodi has about 40 buses an hour nearby at the morning peak, while Majestic has
about 1,375. The weakest links cluster on the eastern Purple line (Hoodi, Seetharampalya,
Hopefarm Channasandra, Sri Sathya Sai Hospital), which is also where most Metro Feeder routes
run. 74 of 88 stations have at least one Metro Feeder route within 400 m.

## Serving and UI

`serving.metro_lines` (geometry simplified to 10 m) and `serving.metro_stations`, served
together by `GET /network/metro` (about 55 KB). The Live Map has a Metro toggle that draws the
lines and stations under the buses. The Network page has a first and last mile map, with
stations coloured by rank, and a list of the weakest bus links.

## Costs and next steps

- Timetabled buses are not the same as buses that turn up. With real bus GPS, the
  performance marts could measure real arrivals at metro-adjacent stops.
- Interpolated metro times are good enough for counts per hour, not for transfer timing. A
  journey planner, such as OpenTripPlanner over both feeds, would need better metro
  stop times.
- There is no fare integration and no ridership data. Hourly station-pair ridership has been
  shared on DataMeet, and that would be the next join.
