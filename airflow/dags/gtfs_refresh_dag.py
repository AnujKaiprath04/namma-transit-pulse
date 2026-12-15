"""Weekly GTFS refresh: download the feed, rebuild bronze -> silver -> gold, check, export.

Why weekly: the community feed changes a few times a month and every step is idempotent
(bronze replaces its feed-version partition, silver MERGEs, gold overwrites), so a run with
no new feed rewrites the same data. The quality step sits before the export on purpose: if
a critical expectation fails (duplicate keys, broken references), the run stops and the API
keeps serving last week's tables.
"""

from __future__ import annotations

from ntp_common import DAG_KWARGS, spark_job

from airflow import DAG

NETWORK_TABLES = (
    "silver.routes",
    "silver.stops",
    "silver.trips",
    "silver.calendar",
    "silver.stop_times",
    "silver.shapes",
    "silver.shape_lines",
    "gold.route_summary",
    "gold.stop_service_frequency",
    "gold.ward_coverage",
    "silver.metro_stations",
    "gold.metro_station_access",
)

with DAG(
    dag_id="gtfs_refresh",
    description="Download BMTC GTFS, rebuild bronze/silver/gold, wards, metro, check, export",
    schedule="0 3 * * 1",  # Mondays 03:00 IST, before the morning peak
    doc_md=__doc__,
    **DAG_KWARGS,
) as dag:
    download = spark_job("download", "jobs.download_gtfs", timeout_min=20)
    bronze = spark_job("bronze", "jobs.bronze_gtfs")
    silver = spark_job("silver", "jobs.silver_gtfs")
    gold = spark_job("gold_network", "jobs.gold_network")
    # Ward boundaries and Census population rarely change, but ward coverage counts served
    # stops, so it is rebuilt with every new feed.
    wards = spark_job("ward_coverage", "jobs.ward_coverage", timeout_min=20)
    # The metro feed is small and changes when BMRCL publishes new timings or a line opens.
    metro = spark_job("metro", "jobs.metro_gtfs", timeout_min=20)
    quality = spark_job(
        "quality",
        "jobs.quality_checks",
        *[arg for t in NETWORK_TABLES for arg in ("--table", t)],
    )
    export = spark_job("export", "jobs.export_serving")

    download >> bronze >> silver >> gold >> wards >> metro >> quality >> export
