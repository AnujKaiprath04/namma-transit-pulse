"""FastAPI app: REST + WebSocket over the Postgres serving tables.

Why the API reads Postgres and never the lake: the dashboard needs answers in milliseconds
and a push channel for live positions. The Spark jobs keep small, query-shaped copies in
`serving.*` (live state from the stream, network and marts from the batch export), so every
endpoint here is one indexed query.

Run locally:
    uvicorn --factory app.main:create_app --reload --port 8000     (from the api/ folder)
OpenAPI docs: http://localhost:8000/docs
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.config import Settings, load_settings
from app.db import Database
from app.deps import AppState
from app.eta import ModelStore
from app.routers import corridors, eta, live, network, ops
from app.sim_control import ControlPublisher, KafkaControl
from app.ws import LiveBroadcaster


def create_app(
    settings: Settings | None = None,
    control: ControlPublisher | None = None,
) -> FastAPI:
    """Build the app; tests pass their own settings and an in-memory control publisher."""
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(settings.postgres_dsn)
        await db.open()
        ctl = control
        if ctl is None:
            kc = KafkaControl(settings.kafka_bootstrap, settings.sim_control_topic)
            kc.start()
            ctl = kc
        state = AppState(settings=settings, db=db, control=ctl, eta=ModelStore(db))
        app.state.ctx = state
        app.state.live = LiveBroadcaster(state)
        app.state.live.start()
        try:
            yield
        finally:
            await app.state.live.stop()
            ctl.close()
            await db.close()

    app = FastAPI(
        title="Namma Transit Pulse API",
        version="0.1.0",
        description=(
            "Live and historical views of a simulated BMTC bus fleet over the unofficial "
            "Vonter/bmtc-gtfs feed. GPS positions are simulated."
        ),
        lifespan=lifespan,
    )
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "PUT", "POST"],
        allow_headers=["*"],
    )
    for r in (ops.router, network.router, live.router, corridors.router, eta.router):
        app.include_router(r)

    @app.websocket("/ws/live")
    async def ws_live(ws: WebSocket) -> None:
        """Snapshot on connect, then changed vehicles and new alerts every ~2 s."""
        await app.state.live.serve(ws)

    return app
