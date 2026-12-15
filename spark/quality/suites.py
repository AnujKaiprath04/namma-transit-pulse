"""Great Expectations suites for the silver and gold Delta tables.

Why expectations live in code and not in a GX project folder: the suites are small, they are
reviewed like any other change, and the same objects run in tests, in `make quality` and in
the Airflow DAGs. Nothing here touches Spark; `jobs.quality_checks` binds each suite to a
DataFrame read from the lake.

Severity:
- ``critical`` (GX default): the data is wrong for every consumer (duplicate keys, broken
  references, impossible values). A failure fails the job, so Airflow stops before the
  export and the API keeps serving yesterday's good tables.
- ``warning``: the data is suspicious but usable (a few stops outside the city box, routes
  with an implausible scheduled speed in the unofficial feed). Recorded, shown on the
  Pipeline page, never blocking.

Thresholds come from profiling feed version 20261204 (see docs/data-dictionary.md), with
headroom so a normal weekly feed refresh passes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import great_expectations.expectations as gxe
from great_expectations.expectations import Expectation
from great_expectations.expectations.metadata_types import FailureSeverity

WARNING = FailureSeverity.WARNING

# Service area used by the stream's GPS validation (wider than the spec's city box, which
# would drop 575 real suburban stops).
LAT_MIN, LAT_MAX = 12.5, 13.5
LON_MIN, LON_MAX = 77.0, 78.1
# GTFS times run past midnight for late trips (e.g. 26:59:46), so allow up to 30 h.
MAX_SERVICE_S = 30 * 3600
SERVICE_CLASSES = [
    "Ordinary",
    "Ordinary Express",
    "Express Vistara",
    "Vajra",
    "Vajra Vistara",
    "Vayu Vajra",
]
OCCUPANCY = [
    "EMPTY",
    "MANY_SEATS_AVAILABLE",
    "FEW_SEATS_AVAILABLE",
    "STANDING_ROOM_ONLY",
    "CRUSHED_STANDING_ROOM_ONLY",
    "FULL",
]
STOP_STATUS = ["INCOMING_AT", "STOPPED_AT", "IN_TRANSIT_TO"]


@dataclass(frozen=True)
class TableSuite:
    """Expectations for one Delta table.

    ``references`` are temp views (``ref_<layer>_<table>``) the job registers before running,
    so `UnexpectedRowsExpectation` queries can check foreign keys across tables.
    ``recent_days`` limits append-only fact tables to their newest partitions: checking the
    whole GPS history every night would grow without bound.
    """

    layer: str
    table: str
    expectations: Sequence[Expectation]
    references: Sequence[tuple[str, str]] = field(default_factory=tuple)
    recent_days: int | None = None
    # Extra columns as Spark SQL expressions, for expectations GX cannot express directly.
    derived: Mapping[str, str] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return f"{self.layer}.{self.table}"


def _not_null(*cols: str, mostly: float = 1.0) -> list[Expectation]:
    return [gxe.ExpectColumnValuesToNotBeNull(column=c, mostly=mostly) for c in cols]


def _orphans(child: str, col: str, parent_view: str, parent_col: str, what: str) -> Expectation:
    """Rows of the batch whose `col` has no match in the parent table."""
    # Table and column names are constants from this module, never user input.
    return gxe.UnexpectedRowsExpectation(
        unexpected_rows_query=(
            f"SELECT c.* FROM {{batch}} c LEFT ANTI JOIN {parent_view} p "  # noqa: S608
            f"ON c.{col} = p.{parent_col} WHERE c.{col} IS NOT NULL"
        ),
        description=f"every {child}.{col} exists in {what}",
    )


SILVER: list[TableSuite] = [
    TableSuite(
        "silver",
        "routes",
        [
            gxe.ExpectTableRowCountToBeBetween(min_value=1_000, max_value=20_000),
            gxe.ExpectColumnValuesToBeUnique(column="route_id"),
            *_not_null("route_id", "route_short_name", "service_class"),
            gxe.ExpectColumnValuesToBeInSet(column="route_type", value_set=[3]),
            gxe.ExpectColumnValuesToBeInSet(
                column="service_class", value_set=SERVICE_CLASSES, severity=WARNING
            ),
        ],
    ),
    TableSuite(
        "silver",
        "stops",
        [
            gxe.ExpectTableRowCountToBeBetween(min_value=2_000, max_value=40_000),
            gxe.ExpectColumnValuesToBeUnique(column="stop_id"),
            *_not_null("stop_id", "stop_name", "stop_lat", "stop_lon"),
            gxe.ExpectColumnValuesToBeBetween(
                column="stop_lat", min_value=LAT_MIN, max_value=LAT_MAX
            ),
            gxe.ExpectColumnValuesToBeBetween(
                column="stop_lon", min_value=LON_MIN, max_value=LON_MAX
            ),
            # Kannada names come from translations.txt; about 2% of stops have none today.
            gxe.ExpectColumnValuesToNotBeNull(column="stop_name_kn", mostly=0.9, severity=WARNING),
        ],
    ),
    TableSuite(
        "silver",
        "trips",
        [
            gxe.ExpectColumnValuesToBeUnique(column="trip_id"),
            *_not_null("trip_id", "route_id", "service_id", "shape_id"),
            gxe.ExpectColumnValuesToBeInSet(column="direction_id", value_set=[0, 1]),
            _orphans("trips", "route_id", "ref_silver_routes", "route_id", "silver.routes"),
            _orphans("trips", "service_id", "ref_silver_calendar", "service_id", "silver.calendar"),
        ],
        references=(("silver", "routes"), ("silver", "calendar")),
    ),
    TableSuite(
        "silver",
        "calendar",
        [
            gxe.ExpectColumnValuesToBeUnique(column="service_id"),
            gxe.ExpectColumnValuesToBeBetween(column="days_per_week", min_value=1, max_value=7),
            gxe.ExpectColumnPairValuesAToBeGreaterThanB(
                column_A="end_date", column_B="start_date", or_equal=True
            ),
        ],
    ),
    TableSuite(
        "silver",
        "stop_times",
        [
            gxe.ExpectCompoundColumnsToBeUnique(column_list=["trip_id", "stop_sequence"]),
            *_not_null("trip_id", "stop_id", "arrival_s", "departure_s"),
            gxe.ExpectColumnValuesToBeBetween(
                column="arrival_s", min_value=0, max_value=MAX_SERVICE_S
            ),
            gxe.ExpectColumnPairValuesAToBeGreaterThanB(
                column_A="departure_s", column_B="arrival_s", or_equal=True
            ),
            _orphans("stop_times", "stop_id", "ref_silver_stops", "stop_id", "silver.stops"),
            _orphans("stop_times", "trip_id", "ref_silver_trips", "trip_id", "silver.trips"),
        ],
        references=(("silver", "stops"), ("silver", "trips")),
    ),
    TableSuite(
        "silver",
        "shapes",
        [
            gxe.ExpectCompoundColumnsToBeUnique(column_list=["shape_id", "shape_pt_sequence"]),
            *_not_null("shape_id", "lat", "lon"),
            gxe.ExpectColumnValuesToBeBetween(
                column="lat", min_value=LAT_MIN, max_value=LAT_MAX, mostly=0.99
            ),
            gxe.ExpectColumnValuesToBeBetween(
                column="lon", min_value=LON_MIN, max_value=LON_MAX, mostly=0.99
            ),
        ],
    ),
    TableSuite(
        "silver",
        "shape_lines",
        [
            gxe.ExpectColumnValuesToBeUnique(column="shape_id"),
            gxe.ExpectColumnValuesToBeBetween(column="n_points", min_value=2),
            gxe.ExpectColumnValuesToBeBetween(
                column="length_m", min_value=100, max_value=200_000, mostly=0.99
            ),
        ],
    ),
    TableSuite(
        "silver",
        "vehicle_positions",
        [
            # The stream deduplicates on (vehicle, timestamp); a duplicate means replay broke.
            gxe.ExpectCompoundColumnsToBeUnique(column_list=["vehicle_id", "timestamp"]),
            *_not_null("vehicle_id", "lat", "lon", "event_ts", "h3_cell"),
            gxe.ExpectColumnValuesToBeBetween(column="lat", min_value=LAT_MIN, max_value=LAT_MAX),
            gxe.ExpectColumnValuesToBeBetween(column="lon", min_value=LON_MIN, max_value=LON_MAX),
            gxe.ExpectColumnValuesToBeBetween(column="speed_kmph", min_value=0, max_value=120),
            gxe.ExpectColumnValuesToBeBetween(column="bearing", min_value=0, max_value=360),
            gxe.ExpectColumnValuesToBeInSet(column="occupancy_status", value_set=OCCUPANCY),
            gxe.ExpectColumnValuesToBeInSet(column="current_status", value_set=STOP_STATUS),
            # More than 2 h late or 1 h early is almost always a wrong trip match.
            gxe.ExpectColumnValuesToBeBetween(
                column="schedule_deviation_s",
                min_value=-3_600,
                max_value=7_200,
                mostly=0.99,
                severity=WARNING,
            ),
            gxe.ExpectColumnMeanToBeBetween(
                column="off_route_int", max_value=0.05, severity=WARNING
            ),
        ],
        recent_days=2,
        derived={"off_route_int": "CAST(off_route AS INT)"},
    ),
]

GOLD: list[TableSuite] = [
    TableSuite(
        "gold",
        "route_summary",
        [
            gxe.ExpectColumnValuesToBeUnique(column="route_id"),
            gxe.ExpectColumnValuesToBeBetween(column="trips_per_weekday", min_value=0),
            gxe.ExpectColumnValuesToBeBetween(
                column="length_km", min_value=0.2, max_value=200, mostly=0.99
            ),
            # The unofficial feed has a handful of routes at ~0 km/h (bad stop times).
            gxe.ExpectColumnValuesToBeBetween(
                column="avg_scheduled_speed_kmph",
                min_value=5,
                max_value=60,
                mostly=0.98,
                severity=WARNING,
            ),
            _orphans("route_summary", "route_id", "ref_silver_routes", "route_id", "silver.routes"),
        ],
        references=(("silver", "routes"),),
    ),
    TableSuite(
        "gold",
        "stop_service_frequency",
        [
            gxe.ExpectCompoundColumnsToBeUnique(column_list=["stop_id", "day_type", "hour"]),
            gxe.ExpectColumnValuesToBeBetween(column="hour", min_value=0, max_value=29),
            gxe.ExpectColumnValuesToBeBetween(column="departures", min_value=1),
        ],
    ),
    TableSuite(
        "gold",
        "ward_coverage",
        [
            gxe.ExpectColumnValuesToBeUnique(column="ward_no"),
            *_not_null("ward_no", "ward_name", "population", "stops", "walk_access_pct"),
            gxe.ExpectColumnValuesToBeBetween(column="population", min_value=1),
            gxe.ExpectColumnValuesToBeBetween(column="area_sq_km", min_value=0, max_value=200),
            gxe.ExpectColumnValuesToBeBetween(column="stops", min_value=0),
            gxe.ExpectColumnValuesToBeBetween(column="walk_access_pct", min_value=0, max_value=100),
            gxe.ExpectColumnValuesToBeBetween(
                column="centroid_lat", min_value=LAT_MIN, max_value=LAT_MAX
            ),
            gxe.ExpectColumnValuesToBeBetween(
                column="centroid_lon", min_value=LON_MIN, max_value=LON_MAX
            ),
            # The 2010 map has 198 wards; far fewer means a truncated download.
            gxe.ExpectTableRowCountToBeBetween(min_value=190, max_value=260),
        ],
    ),
    TableSuite(
        "silver",
        "metro_stations",
        [
            gxe.ExpectColumnValuesToBeUnique(column="station_id"),
            *_not_null("station_id", "station_name", "lat", "lon", "entrances"),
            gxe.ExpectColumnValuesToBeBetween(column="lat", min_value=LAT_MIN, max_value=LAT_MAX),
            gxe.ExpectColumnValuesToBeBetween(column="lon", min_value=LON_MIN, max_value=LON_MAX),
            # Every station is on at least one line; four lines run today.
            gxe.ExpectColumnValuesToBeBetween(column="n_lines", min_value=1, max_value=4),
            gxe.ExpectColumnValuesToBeBetween(column="weekday_trains", min_value=0, max_value=2000),
            # 88 stations in December 2026; far fewer means a broken download or parse.
            gxe.ExpectTableRowCountToBeBetween(min_value=60, max_value=250),
        ],
        derived={"n_lines": "size(lines)"},
    ),
    TableSuite(
        "gold",
        "metro_station_access",
        [
            gxe.ExpectColumnValuesToBeUnique(column="station_id"),
            gxe.ExpectColumnValuesToBeUnique(column="access_rank"),
            *_not_null("station_id", "access_rank", "bus_stops_400m", "bus_routes_400m"),
            # Measured from the nearest entrance; over 5 km means a station far from any bus.
            gxe.ExpectColumnValuesToBeBetween(
                column="nearest_bus_stop_m", min_value=0, max_value=5000
            ),
            gxe.ExpectColumnValuesToBeBetween(column="bus_stops_400m", min_value=0),
            gxe.ExpectColumnValuesToBeBetween(
                column="peak_bus_departures_per_hour", min_value=0, max_value=5000
            ),
            gxe.ExpectColumnPairValuesAToBeGreaterThanB(
                column_A="bus_routes_400m", column_B="feeder_routes_400m", or_equal=True
            ),
        ],
    ),
    TableSuite(
        "gold",
        "corridor_speed_hourly",
        [
            gxe.ExpectCompoundColumnsToBeUnique(column_list=["h3_cell", "hour", "weekday"]),
            gxe.ExpectColumnValuesToBeBetween(column="hour", min_value=0, max_value=23),
            gxe.ExpectColumnValuesToBeBetween(column="weekday", min_value=1, max_value=7),
            gxe.ExpectColumnValuesToBeBetween(column="avg_speed_kmph", min_value=0, max_value=100),
            gxe.ExpectColumnValuesToBeBetween(column="observations", min_value=1),
        ],
    ),
    TableSuite(
        "gold",
        "headway_regularity",
        [
            gxe.ExpectCompoundColumnsToBeUnique(column_list=["route_id", "direction_id", "hour"]),
            gxe.ExpectColumnValuesToBeBetween(column="bunching_rate", min_value=0, max_value=1),
            gxe.ExpectColumnValuesToBeBetween(column="headway_cov", min_value=0),
            gxe.ExpectColumnValuesToBeBetween(column="mean_headway_s", min_value=0),
        ],
    ),
    TableSuite(
        "gold",
        "route_stop_delay",
        [
            gxe.ExpectCompoundColumnsToBeUnique(
                column_list=["route_id", "direction_id", "stop_sequence"]
            ),
            gxe.ExpectColumnValuesToBeBetween(column="observations", min_value=1),
            gxe.ExpectColumnPairValuesAToBeGreaterThanB(
                column_A="p90_delay_s",
                column_B="avg_delay_s",
                or_equal=True,
                mostly=0.95,
                severity=WARNING,
            ),
        ],
    ),
]

GOLD.append(
    # The ETA model's training set (jobs.eta_features): bad rows here become a bad model.
    TableSuite(
        "gold",
        "segment_travel_times",
        [
            *_not_null("route_id", "trip_id", "vehicle_id", "from_stop_id", "to_stop_id"),
            gxe.ExpectCompoundColumnsToBeUnique(
                column_list=["vehicle_id", "trip_id", "service_date", "from_seq"]
            ),
            gxe.ExpectColumnValuesToBeBetween(column="travel_s", min_value=0, max_value=3600),
            gxe.ExpectColumnValuesToBeBetween(column="seg_length_m", min_value=20),
            gxe.ExpectColumnValuesToBeBetween(column="hour", min_value=0, max_value=23),
            gxe.ExpectColumnValuesToBeBetween(column="weekday", min_value=1, max_value=7),
            gxe.ExpectColumnValuesToBeBetween(column="day_type", min_value=0, max_value=2),
            gxe.ExpectColumnValuesToBeBetween(column="seq_frac", min_value=0, max_value=1),
            gxe.ExpectColumnValuesToBeBetween(
                column="mid_lat", min_value=LAT_MIN, max_value=LAT_MAX
            ),
            gxe.ExpectColumnValuesToBeBetween(
                column="mid_lon", min_value=LON_MIN, max_value=LON_MAX
            ),
            # Most segments should be close to the timetable; a flood of 5x outliers means the
            # crossing-time interpolation broke, not that traffic got five times worse.
            gxe.ExpectColumnValuesToBeBetween(
                column="travel_s", max_value=900, mostly=0.99, severity=WARNING
            ),
        ],
    )
)

SUITES: dict[str, list[TableSuite]] = {"silver": SILVER, "gold": GOLD}


def suites_for(layers: Sequence[str], tables: Sequence[str] = ()) -> list[TableSuite]:
    """Suites for the given layers, optionally narrowed to ``layer.table`` names."""
    picked = [s for layer in layers for s in SUITES[layer]]
    if tables:
        unknown = set(tables) - {s.name for s in picked}
        if unknown:
            raise ValueError(f"no suite for {sorted(unknown)}")
        picked = [s for s in picked if s.name in tables]
    return picked
