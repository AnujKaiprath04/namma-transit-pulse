"""WebSocket /ws/live: one shared broadcaster pushes changes to every connected map.

Why one broadcaster instead of a query loop per socket: the cost of a tick (two small queries)
stays the same whether 1 or 500 browsers are watching, and every client sees the same frame.

Why diff by vehicle instead of an `updated_at > cursor` query: the streaming job's upserts
commit a few seconds after their `now()`, so a timestamp cursor can skip rows that commit
late. Reading the ~300 active rows each tick and sending only those whose GPS timestamp
changed is just as cheap and cannot miss an update.

Messages (JSON):
    {"type": "snapshot", "vehicles": [...], "alerts": [...], "conditions": {...}, ...}
    {"type": "update", "vehicles": [...changed], "removed": [ids], "alerts": [...new], ...}
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import WebSocket

from app.deps import AppState, live_filter
from app.models import Alert, Vehicle
from app.routers.live import ALERT_SELECT, VEHICLE_COLS

log = logging.getLogger(__name__)

SNAPSHOT_ALERTS = 50
NEW_ALERT_WINDOW = "10 minutes"


class LiveBroadcaster:
    def __init__(self, state: AppState) -> None:
        self.state = state
        self.clients: set[WebSocket] = set()
        self._sent_vehicles: dict[str, datetime] = {}
        self._sent_alerts: dict[str, datetime] = {}
        self._task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="ws-live-broadcaster")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        for ws in list(self.clients):
            with contextlib.suppress(Exception):
                await ws.close()

    async def serve(self, ws: WebSocket) -> None:
        """Handle one client until it disconnects."""
        await ws.accept()
        try:
            await ws.send_text(json.dumps(await self.snapshot(seed=not self.clients)))
        except Exception:
            log.warning("could not send snapshot", exc_info=True)
            await ws.close(code=1011)
            return
        self.clients.add(ws)
        try:
            while True:  # we only read to notice disconnects; clients may send pings
                await ws.receive_text()
        except Exception:  # WebSocketDisconnect or a broken socket
            log.debug("client left")
        finally:
            self.clients.discard(ws)

    # ------------------------------------------------------------ frames
    async def _vehicles(self) -> list[dict[str, Any]]:
        rows = await self.state.db.fetch_all(
            f"SELECT {VEHICLE_COLS} FROM serving.live_vehicles "  # noqa: S608 - fixed fragments
            f"WHERE {live_filter(self.state.settings)}"
        )
        return [Vehicle(**r).model_dump(mode="json") | {"_ts": r["event_ts"]} for r in rows]

    async def _alerts(self, recent_only: bool) -> list[dict[str, Any]]:
        where = (
            f"WHERE a.created_at > now() - interval '{NEW_ALERT_WINDOW}' " if recent_only else ""
        )
        rows = await self.state.db.fetch_all(
            ALERT_SELECT + where + "ORDER BY a.event_ts DESC LIMIT %s", (SNAPSHOT_ALERTS,)
        )
        return [Alert(**r).model_dump(mode="json") | {"_ts": r["event_ts"]} for r in rows]

    def _meta(self) -> dict[str, Any]:
        return {
            "server_time": datetime.now(UTC).isoformat(),
            "conditions": self.state.control.conditions.as_dict(),
        }

    async def snapshot(self, seed: bool = False) -> dict[str, Any]:
        """Full state for a new client.

        seed=True (first client after an idle period) also resets the diff baseline, so the
        next update carries only real changes instead of every bus again.
        """
        vehicles = await self._vehicles()
        alerts = await self._alerts(recent_only=False)
        if seed:
            self._sent_vehicles = {v["vehicle_id"]: v["_ts"] for v in vehicles}
            self._sent_alerts = {a["alert_id"]: a["_ts"] for a in alerts}
        return {
            "type": "snapshot",
            "vehicles": [_strip(v) for v in vehicles],
            "alerts": [_strip(a) for a in alerts],
            **self._meta(),
        }

    async def diff(self) -> dict[str, Any] | None:
        """Changes since the previous tick, or None if nothing changed."""
        vehicles = await self._vehicles()
        alerts = await self._alerts(recent_only=True)
        changed = [v for v in vehicles if self._sent_vehicles.get(v["vehicle_id"]) != v["_ts"]]
        current = {v["vehicle_id"]: v["_ts"] for v in vehicles}
        removed = sorted(set(self._sent_vehicles) - set(current))
        new_alerts = [a for a in alerts if self._sent_alerts.get(a["alert_id"]) != a["_ts"]]
        self._sent_vehicles = current
        self._sent_alerts = {a["alert_id"]: a["_ts"] for a in alerts}
        if not (changed or removed or new_alerts):
            return None
        return {
            "type": "update",
            "vehicles": [_strip(v) for v in changed],
            "removed": removed,
            "alerts": [_strip(a) for a in new_alerts],
            **self._meta(),
        }

    # ------------------------------------------------------------ loop
    async def _run(self) -> None:
        interval = self.state.settings.ws_interval_s
        while True:
            await asyncio.sleep(interval)
            if not self.clients:
                continue
            try:
                frame = await self.diff()
            except Exception:
                log.warning("live diff failed", exc_info=True)
                continue
            if frame is not None:
                await self.broadcast(json.dumps(frame))

    async def broadcast(self, text: str) -> None:
        clients = list(self.clients)
        results = await asyncio.gather(
            *(ws.send_text(text) for ws in clients), return_exceptions=True
        )
        for ws, res in zip(clients, results, strict=True):
            if isinstance(res, Exception):
                self.clients.discard(ws)


def _strip(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if k != "_ts"}
