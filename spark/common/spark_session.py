"""One place to build a Delta-enabled SparkSession.

Why: Delta Lake needs two SQL extensions plus matching jars, and MinIO needs S3A settings
(path-style access, custom endpoint). Getting any of these wrong fails at write time with
unhelpful errors, so every job and every test goes through `get_spark`.
"""

from __future__ import annotations

import os
import sys

from delta import configure_spark_with_delta_pip
from pyspark.sql import SparkSession

from common.config import Settings, load_settings

# Must match the Hadoop version bundled with PySpark 3.5.x (3.3.4).
HADOOP_AWS_PACKAGES = [
    "org.apache.hadoop:hadoop-aws:3.3.4",
    "com.amazonaws:aws-java-sdk-bundle:1.12.262",
]
# Structured Streaming Kafka source/sink; must match the PySpark version.
KAFKA_PACKAGE = "org.apache.spark:spark-sql-kafka-0-10_2.12:3.5.5"


def get_spark(app_name: str, settings: Settings | None = None, kafka: bool = False) -> SparkSession:
    """Return a SparkSession configured for Delta Lake, S3/MinIO if needed, and Kafka if asked."""
    settings = settings or load_settings()
    # Python workers must match the driver's minor version (venv vs system python).
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    uses_s3 = settings.lake_root.startswith("s3a://")

    builder = (
        SparkSession.builder.appName(app_name)
        .master("local[*]")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config(
            "spark.sql.catalog.spark_catalog",
            "org.apache.spark.sql.delta.catalog.DeltaCatalog",
        )
        .config("spark.driver.memory", settings.driver_memory)
        .config("spark.sql.shuffle.partitions", str(settings.shuffle_partitions))
        .config("spark.sql.session.timeZone", "Asia/Kolkata")
        .config("spark.ui.showConsoleProgress", "false")
        # Small dims are rewritten often; keep Delta from producing thousands of tiny files.
        .config("spark.databricks.delta.optimizeWrite.enabled", "true")
    )

    if uses_s3:
        builder = builder.config(
            "spark.hadoop.fs.s3a.impl", "org.apache.hadoop.fs.s3a.S3AFileSystem"
        )
        if settings.s3_endpoint:
            # MinIO: explicit endpoint + static keys + path-style URLs.
            builder = (
                builder.config("spark.hadoop.fs.s3a.endpoint", settings.s3_endpoint)
                .config("spark.hadoop.fs.s3a.path.style.access", "true")
                .config(
                    "spark.hadoop.fs.s3a.connection.ssl.enabled",
                    str(settings.s3_endpoint.startswith("https")).lower(),
                )
                .config("spark.hadoop.fs.s3a.access.key", settings.s3_access_key or "")
                .config("spark.hadoop.fs.s3a.secret.key", settings.s3_secret_key or "")
            )
        else:
            # AWS: use the EC2 instance role / default credential chain, never static keys.
            builder = builder.config(
                "spark.hadoop.fs.s3a.aws.credentials.provider",
                "com.amazonaws.auth.DefaultAWSCredentialsProviderChain",
            )
            if settings.s3_region:
                # Regional endpoint: without it S3A 3.3.4 talks to us-east-1 and gets 301s.
                builder = builder.config(
                    "spark.hadoop.fs.s3a.endpoint", f"s3.{settings.s3_region}.amazonaws.com"
                ).config("spark.hadoop.fs.s3a.endpoint.region", settings.s3_region)

    ivy_dir = os.getenv("SPARK_IVY_DIR")
    if ivy_dir:
        # Docker image pre-downloads jars here so jobs start without network access.
        builder = builder.config("spark.jars.ivy", ivy_dir)

    extra = (HADOOP_AWS_PACKAGES if uses_s3 else []) + ([KAFKA_PACKAGE] if kafka else [])
    spark = configure_spark_with_delta_pip(builder, extra_packages=extra).getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    return spark
