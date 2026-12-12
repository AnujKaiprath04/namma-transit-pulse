"""Helpers shared by the API tests (kept out of conftest so tests can import them)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.config import Settings
from app.sim_control import Conditions

SIM_NOW = datetime(2025, 12, 8, 3, 30, tzinfo=UTC)  # 09:00 IST, Monday


class FakeControl:
    """In-memory stand-in for KafkaControl."""

    def __init__(self) -> None:
        self.conditions = Conditions()
        self.published: list[tuple[str, dict[str, Any]]] = []
        self.kafka_up = True

    def publish(self, key: str, value: dict[str, Any]) -> None:
        self.published.append((key, value))
        self.conditions.apply(key, value)

    def kafka_ok(self) -> bool:
        return self.kafka_up

    def close(self) -> None:
        pass


def make_settings(dsn: str, **overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "postgres_dsn": dsn,
        "kafka_bootstrap": "unused:9092",
        "sim_control_topic": "bmtc.sim_control",
        "ws_interval_s": 0.2,
        "live_max_age_s": 300,
        "whatif_enabled": True,
    }
    return Settings(**(base | overrides))
