"""API settings, read once from the environment.

Why plain env vars (no settings framework): the API shares `.env` with Compose and the Spark
jobs, so it uses the same variable names (POSTGRES_*, KAFKA_*) and needs nothing extra.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _list(name: str, default: str) -> list[str]:
    return [p.strip() for p in os.getenv(name, default).split(",") if p.strip()]


@dataclass(frozen=True)
class Settings:
    postgres_dsn: str
    kafka_bootstrap: str
    sim_control_topic: str
    # Push interval of the /ws/live broadcaster.
    ws_interval_s: float = 2.0
    # A bus whose row was not refreshed for this many wall-clock seconds is treated as gone
    # (the stream job stopped). 0 disables the filter (handy when replaying old data).
    live_max_age_s: int = 300
    # The what-if endpoints steer the simulator; switch them off on a public deployment.
    whatif_enabled: bool = True
    cors_origins: list[str] = field(default_factory=lambda: ["http://localhost:3000"])


def dsn_from_env() -> str:
    """libpq connection string from the same env vars Compose uses."""
    return (
        f"host={os.getenv('POSTGRES_HOST', 'localhost')} "
        f"port={os.getenv('POSTGRES_PORT', '5432')} "
        f"dbname={os.getenv('POSTGRES_DB', 'transit')} "
        f"user={os.getenv('POSTGRES_USER', 'transit')} "
        f"password={os.getenv('POSTGRES_PASSWORD', '')}"
    )


def load_settings() -> Settings:
    return Settings(
        postgres_dsn=dsn_from_env(),
        kafka_bootstrap=os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:29092"),
        sim_control_topic=os.getenv("KAFKA_TOPIC_SIM_CONTROL", "bmtc.sim_control"),
        ws_interval_s=float(os.getenv("API_WS_INTERVAL_S", "2")),
        live_max_age_s=int(os.getenv("API_LIVE_MAX_AGE_S", "300")),
        whatif_enabled=_bool("API_WHATIF_ENABLED", True),
        cors_origins=_list("API_CORS_ORIGINS", "http://localhost:3000"),
    )
