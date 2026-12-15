# ADR 0011: Ward coverage from 2010 BBMP wards and Census 2011 population

**Status:** accepted (2026-12-15)

## Question

Which parts of Bengaluru does the bus network serve poorly, per resident? Stop counts alone
say little: a central ward with forty stops may still be thin for its population, and an edge
ward with five stops may be mostly farmland. The answer needs ward boundaries and how many
people live in each ward.

## Data

| Option | Boundaries | Population | Verdict |
|---|---|---|---|
| DataMeet `Bangalore/BBMP_oldWards.geojson` | 198 wards, 2010 delimitation | Census 2011 `POP_TOTAL` per ward, plus area and assembly constituency | **Chosen** |
| DataMeet `Bangalore/BBMP.geojson` | 243 wards, 2022 delimitation | None | No population, so no per-resident rate |
| OpenCity (data.opencity.in) | 2022 wards | Projections in some datasets | Downloads sit behind a Cloudflare bot check, so a scheduled job cannot fetch them. Not bypassed |

The chosen file is fetched from raw.githubusercontent.com (overridable with `WARDS_URL`, or
`--from-file` for offline runs). It is licensed CC BY-SA 2.5 India; the README and the map
footnote credit DataMeet.

**Limits, stated where the numbers are shown.** Census 2011 is the last ward-level count
published. Bengaluru grew fastest at its edges since then, so per-resident rates are
optimistic there and the edge wards look better served than they are. Stops outside every
ward (BMTC runs well past the BBMP limit) are not counted.

## Metrics (`gold.ward_coverage`)

- **Served stops only.** A stop counts if a bus calls there on a weekday, according to
  `gold.stop_service_frequency`. The feed also lists parent stations and platform entries
  with no departures of their own; counting those made the wards around the big bus stations
  look better served than they are.
- `stops_per_10k` (headline), `departures_per_1k` (weekday departures from stops in the
  ward), `stops_per_sq_km`, `routes_serving` (distinct routes calling in the ward).
- `walk_access_pct`: share of the ward within 400 m, straight line, of a served stop. 400 m
  is the usual five-minute-walk catchment. The ward is sampled on a 100 m grid. Straight-line
  distance ignores winding roads, so this is an upper bound. A stop just outside the ward
  still counts for the strip along its edge, because people walk across ward lines.
- `coverage_rank`: 1 is the fewest stops per resident; ties share a rank.

On the current feed 4,424 of 9,961 served stops fall inside the 198 wards (BMTC runs far
past the old city limit). The median ward has 5.2 stops per 10,000 residents, and 2.9 % of
residents live in wards where most of the area is beyond 400 m of a stop.

## No GIS stack

Point-in-polygon for ten thousand stops against 198 wards is small. `common/wards.py` does
it in numpy (even-odd rule, holes subtracted, a bounding-box prefilter, first match wins on
shared edges so every stop is counted once). That keeps GeoPandas, Shapely, GDAL and Sedona
out of the Spark image, which matters for an image CI builds on every push. Spark does the
part that is big: joining 2.1 M stop times to count routes per ward, with the small
stop-to-ward table broadcast.

## Serving

`export_serving` writes `serving.ward_coverage` with each ward's geometry simplified to 20 m
(Ramer-Douglas-Peucker, the same code as the route shapes), about 190 KB for the city.
`GET /network/wards` returns it as a GeoJSON FeatureCollection, about 60 KB gzipped. The
Network page colours wards by rank rather than raw value, because every metric is skewed by a
handful of central wards and a linear scale would paint the rest of the city one colour.

## Costs

- The numbers are only as good as 2011 population and a 2010 map. Swapping in the 2022
  wards needs a population source for them; the job and the API would not change.
- Walk access ignores the road network. A routed catchment (OSRM or pgRouting over
  OpenStreetMap) would be the next step.
