# GPS simulator: pure Python (numpy/pandas/confluent-kafka wheels), no JVM.
FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    GTFS_MANIFEST=/app/data/gtfs/latest.json

WORKDIR /app
COPY simulator/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

COPY simulator/simulator /app/simulator
RUN useradd --create-home --uid 10001 sim
USER sim

ENTRYPOINT ["python", "-m", "simulator.main"]
