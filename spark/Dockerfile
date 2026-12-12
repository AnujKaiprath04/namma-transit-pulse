# Spark job runner: Python 3.11 + Java 17 + PySpark 3.5 + Delta 3.2, with the Delta and
# hadoop-aws jars downloaded at build time so `make batch` works offline after the first build.
FROM python:3.11-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-17-jre-headless procps \
    && rm -rf /var/lib/apt/lists/*

# Stable JAVA_HOME on both amd64 and arm64 (Apple Silicon) images.
RUN ln -s "$(ls -d /usr/lib/jvm/java-17-openjdk-* | head -1)" /opt/java

ENV JAVA_HOME=/opt/java \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/spark \
    PYSPARK_PYTHON=python3 \
    SPARK_IVY_DIR=/opt/ivy

WORKDIR /app/spark
COPY spark/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# Warm the Ivy cache with Delta, S3A and Kafka jars (same coordinates as common/spark_session.py).
COPY spark/common /app/spark/common
RUN LAKE_ROOT=s3a://warmup python -c "from common.spark_session import get_spark; get_spark('warmup', kafka=True).stop()" \
    && chmod -R a+rwX /opt/ivy

COPY spark /app/spark
CMD ["python", "-m", "jobs.bronze_gtfs", "--help"]
