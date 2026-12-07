"""What-if controls: change conditions while the simulator runs.

Why: the dashboard's what-if panel (rain, breakdowns, speed-up) needs a way to steer the
simulator live. Controls arrive as JSON on the compacted Kafka topic `bmtc.sim_control`, one
key per control, so a restarted simulator picks up the latest settings and the API only has
to produce a message (no extra service or port).

Message shapes (key -> value):
    "rain"      -> {"rain_mm_per_h": 12.5}
    "speedup"   -> {"speedup": 20}
    "paused"    -> {"paused": true}
    "breakdown" -> {"id": "<unique>", "route_short_name": "500-D", "duration_s": 900}
                   or {"id": "...", "vehicle_id": "KA57F1234"}
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

MAX_SPEEDUP = 120.0
MAX_RAIN_MM = 100.0


@dataclass(frozen=True)
class BreakdownRequest:
    """Ask the simulator to stall one bus (by id, or the first match on a route)."""

    request_id: str
    vehicle_id: str | None
    route_short_name: str | None
    duration_s: float


@dataclass
class Conditions:
    """Current simulation conditions, mutated by control messages."""

    rain_mm_per_h: float = 0.0
    speedup: float = 1.0
    paused: bool = False
    pending_breakdowns: list[BreakdownRequest] = field(default_factory=list)
    _seen_breakdowns: set[str] = field(default_factory=set, repr=False)

    def apply(self, key: str, value: dict[str, Any]) -> bool:
        """Apply one control message; returns False (and logs) if it is invalid."""
        try:
            if key == "rain":
                self.rain_mm_per_h = min(max(float(value["rain_mm_per_h"]), 0.0), MAX_RAIN_MM)
            elif key == "speedup":
                self.speedup = min(max(float(value["speedup"]), 0.1), MAX_SPEEDUP)
            elif key == "paused":
                self.paused = bool(value["paused"])
            elif key == "breakdown":
                req = BreakdownRequest(
                    request_id=str(value["id"]),
                    vehicle_id=value.get("vehicle_id"),
                    route_short_name=value.get("route_short_name"),
                    duration_s=min(max(float(value.get("duration_s", 900)), 60.0), 3600.0),
                )
                if not (req.vehicle_id or req.route_short_name):
                    raise ValueError("breakdown needs vehicle_id or route_short_name")
                # The compacted topic replays the last breakdown on restart; apply each once.
                if req.request_id in self._seen_breakdowns:
                    return True
                self._seen_breakdowns.add(req.request_id)
                self.pending_breakdowns.append(req)
            else:
                raise ValueError(f"unknown control key {key!r}")
        except (KeyError, TypeError, ValueError) as exc:
            log.warning("Ignoring control %s=%s: %s", key, value, exc)
            return False
        log.info("Control applied: %s=%s", key, value)
        return True

    def apply_raw(self, key: bytes | str | None, raw: bytes | str | None) -> bool:
        """Decode a Kafka record and apply it."""
        if key is None or raw is None:
            return False
        k = key.decode() if isinstance(key, bytes) else key
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            log.warning("Ignoring non-JSON control message for %s", k)
            return False
        if not isinstance(value, dict):
            return False
        return self.apply(k, value)

    def take_breakdowns(self) -> list[BreakdownRequest]:
        out, self.pending_breakdowns = self.pending_breakdowns, []
        return out
