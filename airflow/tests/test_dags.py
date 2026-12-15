"""DAG integrity tests: every DAG imports, is wired as intended and records its runs.

Run with an Airflow install (see the `airflow` job in .github/workflows/ci.yml):
    pytest airflow/tests
"""

from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pendulum
import pytest
from airflow.models import DagBag
from airflow.providers.docker.operators.docker import DockerOperator

DAGS_DIR = Path(__file__).resolve().parents[1] / "dags"
sys.path.insert(0, str(DAGS_DIR))

import ntp_common  # noqa: E402

EXPECTED = {
    "gtfs_refresh": [
        "download",
        "bronze",
        "silver",
        "gold_network",
        "ward_coverage",
        "metro",
        "quality",
        "export",
    ],
    "performance": ["gold_performance", "eta_features", "quality", "export", "train_eta"],
    "weather": ["ingest"],
}


@pytest.fixture(scope="module")
def dagbag(monkeypatch_module: pytest.MonkeyPatch) -> DagBag:
    return DagBag(dag_folder=str(DAGS_DIR), include_examples=False)


@pytest.fixture(scope="module")
def monkeypatch_module() -> Any:
    mp = pytest.MonkeyPatch()
    mp.setenv("S3_SECRET_KEY", "not-a-real-secret")
    mp.setenv("POSTGRES_PASSWORD", "not-a-real-password")
    mp.setenv("LAKE_ROOT", "s3a://lakehouse")
    yield mp
    mp.undo()


def test_no_import_errors(dagbag: DagBag) -> None:
    assert dagbag.import_errors == {}
    assert set(dagbag.dag_ids) == set(EXPECTED)


@pytest.mark.parametrize("dag_id", sorted(EXPECTED))
def test_tasks_run_in_order(dagbag: DagBag, dag_id: str) -> None:
    dag = dagbag.dags[dag_id]
    order = [t.task_id for t in dag.topological_sort()]
    assert order == EXPECTED[dag_id]
    for upstream, downstream in itertools.pairwise(order):
        assert dag.get_task(downstream).upstream_task_ids == {upstream}


@pytest.mark.parametrize("dag_id", sorted(EXPECTED))
def test_dag_settings(dagbag: DagBag, dag_id: str) -> None:
    dag = dagbag.dags[dag_id]
    assert dag.catchup is False
    assert dag.max_active_runs == 1
    assert str(dag.timezone.name) == "Asia/Kolkata"
    assert dag.on_failure_callback is ntp_common.record_dag_run
    for task in dag.tasks:
        assert isinstance(task, DockerOperator)
        assert task.pool == ntp_common.SPARK_POOL
        assert task.retries >= 1
        assert task.command[:2] == ["python", "-m"]


def test_quality_runs_before_export(dagbag: DagBag) -> None:
    for dag_id in ("gtfs_refresh", "performance"):
        dag = dagbag.dags[dag_id]
        assert dag.get_task("export").upstream_task_ids == {"quality"}
        assert "jobs.quality_checks" in dag.get_task("quality").command


def test_secrets_stay_out_of_rendered_environment(dagbag: DagBag) -> None:
    task = dagbag.dags["weather"].get_task("ingest")
    assert "S3_SECRET_KEY" not in task.environment
    assert "POSTGRES_PASSWORD" not in task.environment
    assert task._private_environment["POSTGRES_PASSWORD"] == "not-a-real-password"
    assert task.environment["LAKE_ROOT"] == "s3a://lakehouse"


def test_run_record_marks_failed_tasks() -> None:
    tis = [
        SimpleNamespace(task_id="bronze", state="success"),
        SimpleNamespace(task_id="quality", state="failed"),
        SimpleNamespace(task_id="export", state="upstream_failed"),
    ]
    dag_run = SimpleNamespace(
        dag_id="gtfs_refresh",
        run_id="scheduled__2026-12-14",
        run_type="scheduled",
        state="failed",
        logical_date=pendulum.datetime(2026, 12, 14, tz="Asia/Kolkata"),
        start_date=pendulum.datetime(2026, 12, 13, 21, 30, tz="UTC"),
        end_date=pendulum.datetime(2026, 12, 13, 21, 41, tz="UTC"),
        get_task_instances=lambda: tis,
    )
    job, status, _, _, details = ntp_common.run_record({"dag_run": dag_run})
    assert (job, status) == ("airflow.gtfs_refresh", "failed")
    assert json.loads(details)["failed_tasks"] == ["export", "quality"]


def test_record_never_raises_without_a_database() -> None:
    # No Postgres here: the callback must log and return, never fail the DAG run.
    ntp_common.record_dag_run({"dag_run": None})
