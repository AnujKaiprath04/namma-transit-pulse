"""Response and request models.

Why every response is a Pydantic model: the OpenAPI schema at /docs then documents each field,
and the Next.js app generates its TypeScript types from that schema instead of guessing.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

AlertType = Literal["bunching", "stall", "congestion"]


# ---------------------------------------------------------------- health / pipeline
class ComponentStatus(BaseModel):
    ok: bool
    detail: str | None = None


class Health(BaseModel):
    status: Literal["ok", "degraded", "down"]
    postgres: ComponentStatus
    kafka: ComponentStatus
    last_stream_batch_at: datetime | None
    last_export_at: datetime | None


class JobRun(BaseModel):
    job_name: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    rows_written: int | None
    details: dict[str, Any]


class StreamBatch(BaseModel):
    finished_at: datetime
    batch_id: int | None
    input_rows: int | None
    rows_written: int | None
    duration_s: float | None
    rows_per_s: float | None
    rejected_rows: int | None
    active_vehicles: int | None


class TableFreshness(BaseModel):
    table: str
    rows: int
    last_updated: datetime | None
    age_s: float | None


class PipelineStatus(BaseModel):
    latest_runs: list[JobRun] = Field(description="Latest run of each batch job")
    stream_batches: list[StreamBatch]
    freshness: list[TableFreshness]
    quality_checks: list[JobRun] = Field(description="Latest result of each quality suite")
    dag_runs: list[JobRun] = Field(
        description="Last 10 runs of each Airflow DAG (job_name airflow.<dag_id>), newest first"
    )


# ---------------------------------------------------------------- routes and stops
class RouteSummary(BaseModel):
    route_id: str
    route_short_name: str
    route_long_name: str | None
    service_class: str | None
    stops_count: int | None
    length_km: float | None
    trips_per_weekday: int | None


class RouteInfo(RouteSummary):
    has_mobile_ticketing: bool | None
    avg_trips_per_day: float | None
    first_departure: str | None
    last_departure: str | None
    avg_scheduled_speed_kmph: float | None
    avg_trip_duration_min: float | None


class RouteStop(BaseModel):
    stop_sequence: int
    stop_id: str
    stop_name: str
    stop_name_kn: str | None
    lat: float
    lon: float
    dist_m: float | None


class LineStringGeometry(BaseModel):
    type: Literal["LineString"] = "LineString"
    coordinates: list[list[float]]


class ShapeFeature(BaseModel):
    """GeoJSON Feature, ready for MapLibre / deck.gl PathLayer."""

    type: Literal["Feature"] = "Feature"
    geometry: LineStringGeometry
    properties: dict[str, Any]


class RouteDirection(BaseModel):
    direction_id: int
    headsign: str | None
    shape: ShapeFeature | None
    stops: list[RouteStop]


class RouteDetail(BaseModel):
    route: RouteInfo
    directions: list[RouteDirection]


class HeadwayHour(BaseModel):
    direction_id: int
    hour: int
    headways: int
    mean_headway_s: float | None
    headway_cov: float | None
    bunching_rate: float | None


class StopDelay(BaseModel):
    direction_id: int
    stop_sequence: int
    stop_name: str | None
    avg_delay_s: float | None
    p90_delay_s: float | None
    observations: int


class RouteHeadways(BaseModel):
    route_id: str
    hours: list[HeadwayHour]
    stop_delays: list[StopDelay]


class NearbyStop(BaseModel):
    stop_id: str
    stop_code: str | None
    stop_name: str
    stop_name_kn: str | None
    lat: float
    lon: float
    distance_m: float
    weekday_departures: int
    routes_serving: int


class LengthBucket(BaseModel):
    min_km: float
    max_km: float | None = Field(description="None for the open-ended last bucket")
    routes: int


class ClassCount(BaseModel):
    service_class: str
    routes: int
    trips_per_weekday: int


class BusyStop(BaseModel):
    stop_id: str
    stop_name: str
    stop_name_kn: str | None
    lat: float
    lon: float
    weekday_departures: int
    routes_serving: int


class NetworkStats(BaseModel):
    routes: int
    stops: int
    trips_per_weekday: int
    median_route_km: float | None
    length_histogram: list[LengthBucket]
    service_classes: list[ClassCount]
    busiest_stops: list[BusyStop]


class StopFrequency(BaseModel):
    """Compact columnar list for a map layer: [lon, lat, weekday_departures] per stop."""

    columns: list[str] = ["lon", "lat", "weekday_departures"]
    stops: list[tuple[float, float, int]]


class MultiPolygonGeometry(BaseModel):
    type: Literal["MultiPolygon"] = "MultiPolygon"
    coordinates: list[list[list[list[float]]]]


class WardProperties(BaseModel):
    ward_no: int
    ward_name: str
    assembly_constituency: str | None
    population: int = Field(description="Census 2011")
    area_sq_km: float
    population_per_sq_km: float
    stops: int = Field(description="Stops with at least one weekday departure")
    weekday_departures: int
    routes_serving: int
    stops_per_10k: float
    departures_per_1k: float
    stops_per_sq_km: float
    walk_access_pct: float = Field(description="Share of the ward within 400 m of a stop")
    coverage_rank: int = Field(description="1 = fewest stops per resident")
    centroid_lat: float
    centroid_lon: float


class WardFeature(BaseModel):
    type: Literal["Feature"] = "Feature"
    geometry: MultiPolygonGeometry
    properties: WardProperties


class WardCoverage(BaseModel):
    """GeoJSON FeatureCollection of BBMP wards with bus stop coverage."""

    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[WardFeature]
    population: int
    stops_in_wards: int
    median_stops_per_10k: float | None
    population_low_walk_access_pct: float | None = Field(
        description="Share of residents in wards with under half their area near a stop"
    )
    source: str


# ---------------------------------------------------------------- live
class MetroLine(BaseModel):
    route_id: str
    line_name: str = Field(description="Purple, Green, Yellow or Pink")
    route_long_name: str | None
    color: str | None = Field(description="#RRGGBB from the feed")
    weekday_trips: int
    stations: int
    length_km: float
    coords: list[tuple[float, float]] = Field(description="[[lon, lat], ...] simplified to 10 m")


class MetroStation(BaseModel):
    station_id: str
    station_name: str
    station_name_kn: str | None
    lat: float
    lon: float
    lines: list[str] = Field(description="route_ids of the lines calling here")
    is_interchange: bool
    weekday_trains: int
    peak_trains_per_hour: float = Field(description="08:00-09:59, both directions")
    first_train: str | None
    last_train: str | None
    nearest_bus_stop_m: float | None = Field(
        description="Straight line from the nearest entrance to the nearest served bus stop"
    )
    nearest_bus_stop: str | None
    bus_stops_400m: int
    bus_routes_400m: int = Field(description="Distinct public route numbers within 400 m")
    feeder_routes_400m: int = Field(description="BMTC Metro Feeder (MF-*) routes within 400 m")
    feeder_routes: str | None
    bus_departures_400m: int = Field(description="Weekday bus departures within 400 m")
    peak_bus_departures_per_hour: float
    access_rank: int = Field(description="1 = fewest buses an hour at the morning peak")


class MetroNetwork(BaseModel):
    lines: list[MetroLine]
    stations: list[MetroStation]
    median_nearest_bus_stop_m: float | None
    median_peak_buses_per_hour: float | None
    stations_with_feeder: int = Field(description="Stations with a Metro Feeder route in 400 m")
    source: str


class Vehicle(BaseModel):
    vehicle_id: str
    trip_id: str | None
    route_id: str | None
    route_short_name: str | None
    direction_id: int | None
    lat: float
    lon: float
    bearing: float | None
    speed_kmph: float | None
    current_stop_sequence: int | None
    current_status: str | None
    occupancy_status: str | None
    schedule_deviation_s: int | None
    event_ts: datetime


class Alert(BaseModel):
    alert_id: str
    alert_type: AlertType
    severity: str
    route_id: str | None
    route_short_name: str | None
    vehicle_ids: list[str] | None
    lat: float | None
    lon: float | None
    details: dict[str, Any]
    event_ts: datetime
    created_at: datetime


class NetworkSummary(BaseModel):
    active_buses: int
    avg_delay_s: float | None
    on_time_pct: float | None = Field(
        description="Share of active buses between 1 min early and 5 min late"
    )
    bunching_events_last_hour: int
    alerts_last_hour: dict[str, int]
    routes_active: int
    sim_time: datetime | None = Field(description="Latest simulated GPS timestamp")
    network: dict[str, int]


# ---------------------------------------------------------------- corridors
class CorridorInfo(BaseModel):
    corridor_id: str
    name: str
    length_km: float
    cells: int
    waypoints: list[list[float]] = Field(description="[lon, lat] pairs")


class HexSpeed(BaseModel):
    h3_cell: str
    avg_speed_kmph: float | None
    median_speed_kmph: float | None
    observations: int
    vehicles: int
    boundary: list[list[float]] | None = None


class CorridorSpeed(BaseModel):
    hour: int | None
    weekday: int | None
    corridor_id: str | None
    hexes: list[HexSpeed]


class HeatmapCell(BaseModel):
    weekday: int = Field(description="1 = Monday ... 7 = Sunday")
    hour: int
    avg_speed_kmph: float
    observations: int


class CorridorHeatmap(BaseModel):
    corridor: CorridorInfo
    cells: list[HeatmapCell]


# ---------------------------------------------------------------- what-if
class Conditions(BaseModel):
    rain_mm_per_h: float
    speedup: float
    paused: bool
    last_breakdown: dict[str, Any] | None
    updated_at: float | None
    enabled: bool


class RainRequest(BaseModel):
    rain_mm_per_h: float = Field(ge=0, le=100)


class SpeedupRequest(BaseModel):
    speedup: float = Field(ge=0.1, le=120)


class PausedRequest(BaseModel):
    paused: bool


class BreakdownRequest(BaseModel):
    vehicle_id: str | None = Field(default=None, max_length=32)
    route_short_name: str | None = Field(default=None, max_length=64)
    duration_s: int = Field(default=900, ge=60, le=3600)

    @model_validator(mode="after")
    def _one_target(self) -> BreakdownRequest:
        if not (self.vehicle_id or self.route_short_name):
            raise ValueError("give vehicle_id or route_short_name")
        return self


class BreakdownAccepted(BaseModel):
    id: str
    vehicle_id: str | None
    route_short_name: str | None
    duration_s: int


# ---------------------------------------------------------------- ETA model
class EtaStop(BaseModel):
    stop_sequence: int
    stop_id: str
    stop_name: str
    stop_name_kn: str | None
    distance_m: float = Field(description="Metres along the route from the bus to the stop")
    eta_s: float = Field(description="Predicted seconds until the bus reaches the stop")
    timetable_s: float = Field(description="Seconds the timetable allows for the same stretch")


class VehicleEta(BaseModel):
    vehicle_id: str
    route_id: str | None
    route_short_name: str | None
    as_of: datetime = Field(description="Time of the bus's latest position (simulated clock)")
    schedule_deviation_s: int | None
    source: Literal["model", "timetable"] = Field(
        description="model = XGBoost segment model; timetable = no model published yet"
    )
    model_version: str | None
    stops: list[EtaStop]


class EtaModelInfo(BaseModel):
    version: str
    trained_at: datetime
    target: str
    rows: dict[str, int]
    test_period: dict[str, str]
    segment: dict[str, dict[str, float]] = Field(
        description="Test-set error per segment for the model and both baselines"
    )
    horizon: dict[str, dict[str, float]] = Field(
        description="Test-set MAE of ETAs 1, 3, 5 and 10 stops ahead, per method"
    )
    feature_importance: dict[str, float]
