"""Bus ETAs from the XGBoost segment model, and the model's test-set report."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from app.deps import State
from app.eta import MODEL_NAME, predict_etas
from app.models import EtaModelInfo, EtaStop, VehicleEta

router = APIRouter(tags=["eta"])

STOPS_SQL = (
    "SELECT rs.stop_sequence, rs.stop_id, s.stop_name, s.stop_name_kn, s.lat, s.lon, "
    "rs.dist_m, rs.sched_offset_s "
    "FROM serving.route_stops rs JOIN serving.stops s USING (stop_id) "
    "WHERE rs.route_id = %s AND rs.direction_id = %s ORDER BY rs.stop_sequence"
)


@router.get("/vehicles/{vehicle_id}/eta", response_model=VehicleEta)
async def vehicle_eta(
    state: State,
    vehicle_id: str,
    limit: Annotated[int, Query(ge=1, le=30, description="How many upcoming stops")] = 6,
) -> VehicleEta:
    """Predicted arrival at the bus's next stops, with the timetable's time for comparison."""
    vehicle = await state.db.fetch_one(
        "SELECT v.vehicle_id, v.route_id, v.route_short_name, v.direction_id, "
        "v.dist_along_shape_m, v.schedule_deviation_s, v.event_ts, r.service_class "
        "FROM serving.live_vehicles v LEFT JOIN serving.routes r USING (route_id) "
        "WHERE v.vehicle_id = %s",
        (vehicle_id,),
    )
    if vehicle is None:
        raise HTTPException(404, f"vehicle {vehicle_id!r} is not on the road")
    stops = []
    if vehicle["route_id"] is not None and vehicle["dist_along_shape_m"] is not None:
        stops = await state.db.fetch_all(STOPS_SQL, (vehicle["route_id"], vehicle["direction_id"]))
    model = await state.eta.get()
    etas = predict_etas(vehicle, stops, vehicle["service_class"], model, limit)
    return VehicleEta(
        vehicle_id=vehicle["vehicle_id"],
        route_id=vehicle["route_id"],
        route_short_name=vehicle["route_short_name"],
        as_of=vehicle["event_ts"],
        schedule_deviation_s=vehicle["schedule_deviation_s"],
        source="model" if model else "timetable",
        model_version=model.version if model else None,
        stops=[EtaStop(**e.__dict__) for e in etas],
    )


@router.get("/models/eta", response_model=EtaModelInfo)
async def eta_model(state: State) -> EtaModelInfo:
    """The published ETA model: how it did against the timetable and historical baselines."""
    model = await state.eta.get()
    if model is None:
        raise HTTPException(404, f"no {MODEL_NAME} model published yet: run `make eta`")
    m = model.metrics
    return EtaModelInfo(
        version=model.version,
        trained_at=model.trained_at,
        target=model.target,
        rows=m.get("rows", {}),
        test_period=m.get("test_period", {}),
        segment=m.get("segment", {}),
        horizon=m.get("horizon", {}),
        feature_importance=m.get("feature_importance", {}),
    )
