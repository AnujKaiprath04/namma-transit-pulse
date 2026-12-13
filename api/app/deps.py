"""FastAPI dependencies: shared objects created once in the app lifespan."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request

from app.config import Settings
from app.db import Database
from app.eta import ModelStore
from app.sim_control import ControlPublisher


@dataclass
class AppState:
    settings: Settings
    db: Database
    control: ControlPublisher
    eta: ModelStore


def get_state(request: Request) -> AppState:
    state: AppState = request.app.state.ctx
    return state


State = Annotated[AppState, Depends(get_state)]


def live_filter(settings: Settings, alias: str = "") -> str:
    """SQL predicate that keeps buses refreshed recently (empty when disabled)."""
    if settings.live_max_age_s <= 0:
        return "TRUE"
    col = f"{alias}.updated_at" if alias else "updated_at"
    return f"{col} > now() - make_interval(secs => {int(settings.live_max_age_s)})"
