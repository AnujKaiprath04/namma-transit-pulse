"""Hourly Bengaluru weather from Open-Meteo into bronze.weather_raw and silver.weather_hourly.

Why hourly: Open-Meteo updates its model hourly, and each call returns the last two days, so
a missed run heals itself on the next one (the silver table MERGEs on the hour).
"""

from __future__ import annotations

from datetime import timedelta

from ntp_common import DAG_KWARGS, spark_job

from airflow import DAG

with DAG(
    dag_id="weather",
    description="Ingest hourly weather for Bengaluru (Open-Meteo, no API key)",
    schedule="5 * * * *",  # a few minutes past the hour, after the model update
    doc_md=__doc__,
    dagrun_timeout=timedelta(minutes=30),
    **DAG_KWARGS,
) as dag:
    spark_job("ingest", "jobs.weather_ingest", "--past-days", "2", timeout_min=15)
