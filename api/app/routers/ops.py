"""Health, pipeline status and the what-if controls."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Response

from app.deps import AppState, State
from app.models import (
    BreakdownAccepted,
    BreakdownRequest,
    ComponentStatus,
    Conditions,
    Health,
    JobRun,
    PausedRequest,
    PipelineStatus,
    RainRequest,
    SpeedupRequest,
    StreamBatch,
    TableFreshness,
)

router = APIRouter(tags=["ops"])

STREAM_JOB = "stream_positions.live"
EXPORT_JOB = "export_serving"


@router.get("/health", response_model=Health)
async def health(state: State, response: Response) -> Health:
    """503 only when Postgres is down (nothing can be served); Kafka down = degraded."""
    pg = ComponentStatus(ok=True)
    last_stream = last_export = None
    try:
        row = await asyncio.wait_for(
            state.db.fetch_one(
                "SELECT max(finished_at) FILTER (WHERE job_name = %s) AS stream, "
                "max(finished_at) FILTER (WHERE job_name = %s) AS export "
                "FROM serving.pipeline_runs",
                (STREAM_JOB, EXPORT_JOB),
            ),
            timeout=3,
        )
        if row:
            last_stream, last_export = row["stream"], row["export"]
    except Exception as exc:
        pg = ComponentStatus(ok=False, detail=type(exc).__name__)
    kafka_ok = await asyncio.to_thread(state.control.kafka_ok)
    kafka = ComponentStatus(ok=kafka_ok, detail=None if kafka_ok else "broker unreachable")
    status: Literal["ok", "degraded", "down"] = "ok"
    if not pg.ok:
        status = "down"
    elif not kafka.ok:
        status = "degraded"
    if not pg.ok:
        response.status_code = 503
    return Health(
        status=status,
        postgres=pg,
        kafka=kafka,
        last_stream_batch_at=last_stream,
        last_export_at=last_export,
    )


@router.get("/pipeline/status", response_model=PipelineStatus)
async def pipeline_status(state: State) -> PipelineStatus:
    """Latest run per job, recent stream micro-batches, table freshness, quality checks."""
    latest = await state.db.fetch_all(
        "SELECT DISTINCT ON (job_name) job_name, status, started_at, finished_at, rows_written, "
        "details FROM serving.pipeline_runs "
        "WHERE job_name NOT LIKE 'quality.%%' AND job_name NOT LIKE 'airflow.%%' "
        "ORDER BY job_name, started_at DESC"
    )
    batches = await state.db.fetch_all(
        """
        SELECT finished_at, (details->>'batch_id')::int AS batch_id,
               (details->>'input_rows')::int AS input_rows, rows_written,
               (details->>'duration_s')::float8 AS duration_s,
               (details->>'rows_per_s')::float8 AS rows_per_s,
               (details->>'rejected_rows')::int AS rejected_rows,
               (details->>'active_vehicles')::int AS active_vehicles
        FROM serving.pipeline_runs WHERE job_name = %s
        ORDER BY run_id DESC LIMIT 60
        """,
        (STREAM_JOB,),
    )
    freshness = await state.db.fetch_all(
        """
        SELECT 'serving.live_vehicles' AS table, count(*)::int AS rows,
               max(updated_at) AS last_updated FROM serving.live_vehicles
        UNION ALL
        SELECT 'serving.live_alerts', count(*)::int, max(created_at) FROM serving.live_alerts
        UNION ALL
        SELECT 'serving.routes (export)', (SELECT count(*)::int FROM serving.routes),
               (SELECT max(finished_at) FROM serving.pipeline_runs WHERE job_name = %s)
        """,
        (EXPORT_JOB,),
    )
    quality = await state.db.fetch_all(
        "SELECT DISTINCT ON (job_name) job_name, status, started_at, finished_at, rows_written, "
        "details FROM serving.pipeline_runs WHERE job_name LIKE 'quality.%%' "
        "ORDER BY job_name, started_at DESC"
    )
    dag_runs = await state.db.fetch_all(
        """
        SELECT job_name, status, started_at, finished_at, rows_written, details FROM (
            SELECT *, row_number() OVER (PARTITION BY job_name ORDER BY started_at DESC) AS n
            FROM serving.pipeline_runs WHERE job_name LIKE 'airflow.%%'
        ) r WHERE n <= 10 ORDER BY job_name, started_at DESC
        """
    )
    now = await state.db.fetch_one("SELECT now() AS now")
    assert now is not None
    return PipelineStatus(
        latest_runs=[JobRun(**r) for r in latest],
        stream_batches=[StreamBatch(**b) for b in reversed(batches)],
        freshness=[
            TableFreshness(
                **f,
                age_s=(now["now"] - f["last_updated"]).total_seconds()
                if f["last_updated"]
                else None,
            )
            for f in freshness
        ],
        quality_checks=[JobRun(**q) for q in quality],
        dag_runs=[JobRun(**r) for r in dag_runs],
    )


# ---------------------------------------------------------------- what-if
def _conditions(state: AppState) -> Conditions:
    return Conditions(**state.control.conditions.as_dict(), enabled=state.settings.whatif_enabled)


async def _publish(state: AppState, key: str, value: dict[str, Any]) -> None:
    if not state.settings.whatif_enabled:
        raise HTTPException(403, "what-if controls are disabled on this deployment")
    try:
        await asyncio.to_thread(state.control.publish, key, value)
    except Exception as exc:
        raise HTTPException(503, f"could not publish control: {exc}") from exc


@router.get("/whatif", response_model=Conditions, tags=["what-if"])
async def get_conditions(state: State) -> Conditions:
    """Controls currently in force (read back from the compacted control topic)."""
    return _conditions(state)


@router.put("/whatif/rain", response_model=Conditions, tags=["what-if"])
async def set_rain(state: State, body: RainRequest) -> Conditions:
    """Rain slows every bus (about 3% per mm/h, capped)."""
    await _publish(state, "rain", body.model_dump())
    return _conditions(state)


@router.put("/whatif/speedup", response_model=Conditions, tags=["what-if"])
async def set_speedup(state: State, body: SpeedupRequest) -> Conditions:
    """Simulated seconds per real second."""
    await _publish(state, "speedup", body.model_dump())
    return _conditions(state)


@router.put("/whatif/paused", response_model=Conditions, tags=["what-if"])
async def set_paused(state: State, body: PausedRequest) -> Conditions:
    await _publish(state, "paused", body.model_dump())
    return _conditions(state)


@router.post(
    "/whatif/breakdown", response_model=BreakdownAccepted, status_code=202, tags=["what-if"]
)
async def breakdown(state: State, body: BreakdownRequest) -> BreakdownAccepted:
    """Stall one bus (by id, or the first running bus on a route) for `duration_s`."""
    accepted = BreakdownAccepted(id=uuid.uuid4().hex[:12], **body.model_dump())
    await _publish(state, "breakdown", accepted.model_dump(exclude_none=True))
    return accepted


@router.post("/whatif/reset", response_model=Conditions, tags=["what-if"])
async def reset(state: State) -> Conditions:
    """Clear rain and un-pause (speed-up is left as is)."""
    await _publish(state, "rain", {"rain_mm_per_h": 0.0})
    await _publish(state, "paused", {"paused": False})
    return _conditions(state)
