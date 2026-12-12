"""Corridor speeds from the gold mart `corridor_speed_hourly` (H3 cell x hour x weekday)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from app.corridors import CORRIDORS, cell_boundary, corridor_cells, corridor_length_km
from app.deps import State
from app.models import CorridorHeatmap, CorridorInfo, CorridorSpeed, HeatmapCell, HexSpeed

router = APIRouter(prefix="/corridors", tags=["corridors"])


def _info(corridor_id: str) -> CorridorInfo:
    c = CORRIDORS[corridor_id]
    return CorridorInfo(
        corridor_id=c.corridor_id,
        name=c.name,
        length_km=corridor_length_km(corridor_id),
        cells=len(corridor_cells(corridor_id)),
        waypoints=[[lon, lat] for lat, lon in c.waypoints],
    )


def _require(corridor_id: str) -> None:
    if corridor_id not in CORRIDORS:
        raise HTTPException(404, f"unknown corridor {corridor_id!r}; see GET /corridors")


@router.get("", response_model=list[CorridorInfo])
async def list_corridors() -> list[CorridorInfo]:
    """The named arterials (approximate waypoints) the Corridors page can pick from."""
    return [_info(cid) for cid in CORRIDORS]


@router.get("/speed", response_model=CorridorSpeed)
async def corridor_speed(
    state: State,
    hour: Annotated[int | None, Query(ge=0, le=23)] = None,
    weekday: Annotated[int | None, Query(ge=1, le=7, description="1 = Monday")] = None,
    corridor: Annotated[str | None, Query(description="corridor_id from /corridors")] = None,
    geometry: Annotated[bool, Query(description="include hexagon outlines")] = False,
) -> CorridorSpeed:
    """Average speed per H3 hex; leave hour/weekday empty to average over all of them."""
    where = ["TRUE"]
    params: dict[str, Any] = {}
    if hour is not None:
        where.append("hour = %(hour)s")
        params["hour"] = hour
    if weekday is not None:
        where.append("weekday = %(weekday)s")
        params["weekday"] = weekday
    if corridor is not None:
        _require(corridor)
        where.append("h3_cell = ANY(%(cells)s)")
        params["cells"] = list(corridor_cells(corridor))
    rows = await state.db.fetch_all(
        f"""
        SELECT h3_cell,
               round((sum(avg_speed_kmph * observations) / nullif(sum(observations), 0))::numeric,
                     2)::float8 AS avg_speed_kmph,
               round(avg(median_speed_kmph)::numeric, 2)::float8 AS median_speed_kmph,
               sum(observations)::int AS observations,
               max(vehicles)::int AS vehicles
        FROM serving.corridor_speed_hourly
        WHERE {" AND ".join(where)}
        GROUP BY h3_cell ORDER BY h3_cell
        """,  # noqa: S608 - fixed fragments
        params,
    )
    hexes = [
        HexSpeed(**r, boundary=cell_boundary(r["h3_cell"]) if geometry else None) for r in rows
    ]
    return CorridorSpeed(hour=hour, weekday=weekday, corridor_id=corridor, hexes=hexes)


@router.get("/{corridor_id}/heatmap", response_model=CorridorHeatmap)
async def corridor_heatmap(state: State, corridor_id: str) -> CorridorHeatmap:
    """Hour x weekday matrix of observation-weighted average speed along the corridor."""
    _require(corridor_id)
    rows: list[dict[str, Any]] = await state.db.fetch_all(
        """
        SELECT weekday, hour,
               round((sum(avg_speed_kmph * observations) / sum(observations))::numeric,
                     2)::float8 AS avg_speed_kmph,
               sum(observations)::int AS observations
        FROM serving.corridor_speed_hourly
        WHERE h3_cell = ANY(%s) AND observations > 0
        GROUP BY weekday, hour ORDER BY weekday, hour
        """,
        (list(corridor_cells(corridor_id)),),
    )
    return CorridorHeatmap(corridor=_info(corridor_id), cells=[HeatmapCell(**r) for r in rows])
