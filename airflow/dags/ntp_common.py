"""Shared pieces for the Namma Transit Pulse DAGs.

Why Airflow starts each job as a container (DockerOperator) instead of running Spark inside
the Airflow image: the Spark image already has Java 17, PySpark, Delta and the job code, and
it is the same image `make batch` and the stream use. Airflow stays a stock image that only
schedules, retries and records; a job behaves identically whether a person or the scheduler
starts it.

Airflow reaches Docker through a socket proxy (`docker-proxy` in docker-compose.yml) that only
allows the container and image calls DockerOperator needs, rather than mounting the Docker
socket into the scheduler.

Every DAG run is also written to ``serving.pipeline_runs`` as ``airflow.<dag_id>`` by the
callbacks below, so the dashboard's Pipeline page shows schedules without talking to Airflow.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import timedelta
from typing import Any

import pendulum
from airflow.providers.docker.operators.docker import DockerOperator
from docker.types import Mount

log = logging.getLogger(__name__)

IST = pendulum.timezone("Asia/Kolkata")
START = pendulum.datetime(2026, 12, 1, tz=IST)

SPARK_IMAGE = os.getenv("NTP_SPARK_IMAGE", "namma-transit-pulse/spark:local")
DOCKER_URL = os.getenv("NTP_DOCKER_URL", "tcp://docker-proxy:2375")
DOCKER_NETWORK = os.getenv("NTP_DOCKER_NETWORK", "namma-transit-pulse_default")
# Absolute path of the repository on the Docker host: job containers bind-mount its data/.
HOST_DIR = os.getenv("NTP_HOST_DIR", "")
SPARK_POOL = "spark"  # one slot (created by airflow-init): one JVM at a time on a laptop

# Passed to job containers. Plain settings are visible in the Airflow UI; secrets go through
# `private_environment`, which Airflow neither templates nor renders.
PUBLIC_ENV = (
    "LAKE_ROOT",
    "S3_ENDPOINT",
    "KAFKA_BOOTSTRAP_SERVERS",
    "GTFS_URL",
    "GTFS_ZIP_PATH",
    "SPARK_DRIVER_MEMORY",
    "SPARK_SHUFFLE_PARTITIONS",
    "POSTGRES_HOST",
    "POSTGRES_PORT",
    "POSTGRES_DB",
    "POSTGRES_USER",
)
SECRET_ENV = ("S3_ACCESS_KEY", "S3_SECRET_KEY", "POSTGRES_PASSWORD")

DEFAULT_ARGS: dict[str, Any] = {
    "owner": "namma-transit-pulse",
    "retries": 1,
    "retry_delay": timedelta(minutes=5),
}


def _env(keys: tuple[str, ...]) -> dict[str, str]:
    return {k: os.environ[k] for k in keys if os.environ.get(k)}


def spark_job(task_id: str, module: str, *args: str, timeout_min: int = 60) -> DockerOperator:
    """A task that runs ``python -m <module> <args>`` in the Spark image."""
    mounts = [Mount(source=f"{HOST_DIR}/data", target="/app/data", type="bind")] if HOST_DIR else []
    return DockerOperator(
        task_id=task_id,
        image=SPARK_IMAGE,
        command=["python", "-m", module, *args],
        docker_url=DOCKER_URL,
        network_mode=DOCKER_NETWORK,
        mounts=mounts,
        mount_tmp_dir=False,  # the proxy host has no Airflow temp dir to bind
        environment={**_env(PUBLIC_ENV), "GX_ANALYTICS_ENABLED": "false"},
        private_environment=_env(SECRET_ENV),
        auto_remove="success",
        force_pull=False,
        pool=SPARK_POOL,
        execution_timeout=timedelta(minutes=timeout_min),
    )


def _dsn() -> str:
    env = os.getenv
    return (
        f"host={env('POSTGRES_HOST', 'postgres')} port={env('POSTGRES_PORT', '5432')} "
        f"dbname={env('POSTGRES_DB', 'transit')} user={env('POSTGRES_USER', 'transit')} "
        f"password={env('POSTGRES_PASSWORD', '')}"
    )


def run_record(context: dict[str, Any]) -> tuple[str, str, Any, Any, str]:
    """(job_name, status, started_at, finished_at, details JSON) for one finished DAG run."""
    dag_run = context["dag_run"]
    tis = dag_run.get_task_instances()
    states = {ti.task_id: str(ti.state) for ti in tis}
    failed = sorted(t for t, s in states.items() if s in ("failed", "upstream_failed"))
    status = "failed" if failed or str(dag_run.state) == "failed" else "success"
    details = {
        "dag_id": dag_run.dag_id,
        "run_id": dag_run.run_id,
        "run_type": str(dag_run.run_type),
        "logical_date": dag_run.logical_date.isoformat() if dag_run.logical_date else None,
        "tasks": states,
        "failed_tasks": failed,
    }
    return (
        f"airflow.{dag_run.dag_id}",
        status,
        dag_run.start_date,
        dag_run.end_date or pendulum.now("UTC"),
        json.dumps(details),
    )


def record_dag_run(context: dict[str, Any]) -> None:
    """DAG success/failure callback: log the run for the Pipeline page.

    Never raises: a dashboard log line must not turn a good run red or hide a real failure.
    """
    try:
        import psycopg2  # in the Airflow image; imported lazily so DAG parsing stays fast

        row = run_record(context)
        with psycopg2.connect(_dsn()) as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO serving.pipeline_runs"
                " (job_name, status, started_at, finished_at, details)"
                " VALUES (%s, %s, %s, %s, %s::jsonb)",
                row,
            )
    except Exception:
        log.exception("could not record the DAG run in serving.pipeline_runs")


DAG_KWARGS: dict[str, Any] = {
    "start_date": START,
    "catchup": False,
    "max_active_runs": 1,
    "default_args": DEFAULT_ARGS,
    "on_success_callback": record_dag_run,
    "on_failure_callback": record_dag_run,
    "tags": ["namma-transit-pulse"],
}
