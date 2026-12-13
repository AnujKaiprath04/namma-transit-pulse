"""Nightly performance marts from the day's GPS: corridor speeds, headways, stop delays.

Why nightly and not in the stream: headway regularity and hour x weekday speeds need whole
hours of history and a sort per route; doing that every micro-batch would slow the live path
for numbers that only change meaningfully once a day. Quality runs on the GPS that fed the
marts and on the marts themselves before they are exported.
"""

from __future__ import annotations

from ntp_common import DAG_KWARGS, spark_job

from airflow import DAG

PERFORMANCE_TABLES = (
    "silver.vehicle_positions",
    "gold.corridor_speed_hourly",
    "gold.headway_regularity",
    "gold.route_stop_delay",
)

with DAG(
    dag_id="performance",
    description="Rebuild gold performance marts from silver GPS, validate, export",
    schedule="30 2 * * *",  # 02:30 IST, the quietest hour for buses
    doc_md=__doc__,
    **DAG_KWARGS,
) as dag:
    marts = spark_job("gold_performance", "jobs.gold_performance", "--days", "7")
    quality = spark_job(
        "quality",
        "jobs.quality_checks",
        *[arg for t in PERFORMANCE_TABLES for arg in ("--table", t)],
    )
    export = spark_job("export", "jobs.export_serving")

    marts >> quality >> export
