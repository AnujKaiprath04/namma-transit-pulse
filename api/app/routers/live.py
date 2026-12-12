"""Live state: vehicle positions and alerts written by the streaming job."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from app.deps import State, live_filter
from app.models import Alert, AlertType, Vehicle

router = APIRouter(tags=["live"])

VEHICLE_COLS = (
    "vehicle_id, trip_id, route_id, route_short_name, direction_id, lat, lon, bearing, "
    "speed_kmph, current_stop_sequence, current_status, occupancy_status, "
    "schedule_deviation_s, event_ts"
)
ALERT_SELECT = (
    "SELECT a.alert_id, a.alert_type, a.severity, a.route_id, r.route_short_name, "
    "a.vehicle_ids, a.lat, a.lon, a.details, a.event_ts, a.created_at "
    "FROM serving.live_alerts a LEFT JOIN serving.routes r USING (route_id) "
)


def parse_bbox(bbox: str) -> tuple[float, float, float, float]:
    """'minLon,minLat,maxLon,maxLat' (the order MapLibre's getBounds().toArray() flattens to)."""
    try:
        min_lon, min_lat, max_lon, max_lat = (float(p) for p in bbox.split(","))
    except ValueError as exc:
        raise HTTPException(422, "bbox must be minLon,minLat,maxLon,maxLat") from exc
    if min_lon > max_lon or min_lat > max_lat:
        raise HTTPException(422, "bbox min must be <= max")
    return min_lon, min_lat, max_lon, max_lat


@router.get("/vehicles/live", response_model=list[Vehicle])
async def vehicles_live(
    state: State,
    bbox: Annotated[str | None, Query(description="minLon,minLat,maxLon,maxLat")] = None,
    route_id: str | None = None,
) -> list[dict[str, Any]]:
    """Latest position of every active bus, optionally inside a map viewport or on one route."""
    where = [live_filter(state.settings)]
    params: dict[str, Any] = {}
    if bbox:
        params["min_lon"], params["min_lat"], params["max_lon"], params["max_lat"] = parse_bbox(
            bbox
        )
        where.append(
            "lon BETWEEN %(min_lon)s AND %(max_lon)s AND lat BETWEEN %(min_lat)s AND %(max_lat)s"
        )
    if route_id:
        where.append("route_id = %(route_id)s")
        params["route_id"] = route_id
    return await state.db.fetch_all(
        f"SELECT {VEHICLE_COLS} FROM serving.live_vehicles "  # noqa: S608 - fixed fragments
        f"WHERE {' AND '.join(where)} ORDER BY vehicle_id",
        params,
    )


@router.get("/alerts", response_model=list[Alert])
async def alerts(
    state: State,
    type: Annotated[AlertType | None, Query(description="bunching, stall or congestion")] = None,
    since: Annotated[
        datetime | None, Query(description="Only alerts at or after this (simulated) time")
    ] = None,
    route_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[dict[str, Any]]:
    """Alert history (the stream keeps 24 h), newest first."""
    where = ["TRUE"]
    params: dict[str, Any] = {"limit": limit}
    if type:
        where.append("a.alert_type = %(type)s")
        params["type"] = type
    if since:
        where.append("a.event_ts >= %(since)s")
        params["since"] = since
    if route_id:
        where.append("a.route_id = %(route_id)s")
        params["route_id"] = route_id
    return await state.db.fetch_all(
        ALERT_SELECT + f"WHERE {' AND '.join(where)} "
        "ORDER BY a.event_ts DESC, a.alert_id LIMIT %(limit)s",
        params,
    )
