"""Nightly performance marts from the day's GPS, and the ETA model retrained on them.

Why nightly and not in the stream: headway regularity and hour x weekday speeds need whole
hours of history and a sort per route; doing that every micro-batch would slow the live path
for numbers that only change meaningfully once a day. Quality runs on the GPS that fed the
marts and on the marts themselves before they are exported.

The ETA model retrains on the refreshed segment travel times only after their quality suite
passes, and train_eta publishes a new version only if it beats the historical baseline, so a
bad night of GPS cannot replace a good model.
"""

from __future__ import annotations

from ntp_common import DAG_KWARGS, spark_job

from airflow import DAG

PERFORMANCE_TABLES = (
    "silver.vehicle_positions",
    "gold.corridor_speed_hourly",
    "gold.headway_regularity",
    "gold.route_stop_delay",
    "gold.segment_travel_times",
)

with DAG(
    dag_id="performance",
    description="Rebuild gold performance marts from silver GPS, validate, export",
    schedule="30 2 * * *",  # 02:30 IST, the quietest hour for buses
    doc_md=__doc__,
    **DAG_KWARGS,
) as dag:
    marts = spark_job("gold_performance", "jobs.gold_performance", "--days", "7")
    segments = spark_job("eta_features", "jobs.eta_features", "--days", "14")
    quality = spark_job(
        "quality",
        "jobs.quality_checks",
        *[arg for t in PERFORMANCE_TABLES for arg in ("--table", t)],
    )
    export = spark_job("export", "jobs.export_serving")
    train = spark_job("train_eta", "jobs.train_eta")

    # One Spark job at a time (pool "spark"), so a straight line costs nothing in wall time.
    marts >> segments >> quality >> export >> train
