# ADR 0008: Orchestration and data quality

**Status:** accepted (2026-12-13)

## Airflow runs jobs as containers

Airflow schedules the batch side: the weekly GTFS refresh, the nightly performance marts and
hourly weather. The options for how a task runs Spark were:

| Option | Trade-off |
|---|---|
| Spark inside a custom Airflow image | Two images to keep in sync (Java, PySpark, Delta jars, job code); Airflow workers need several GB of RAM |
| SparkSubmitOperator to a Spark cluster | Needs a standalone master and workers that the laptop setup does not otherwise need |
| **DockerOperator with the existing Spark image** | One image for `make`, the stream and Airflow; Airflow stays stock |

We use DockerOperator. Its cost is Docker access from Airflow. Mounting `/var/run/docker.sock`
into Airflow would give the scheduler root on the host. Instead, a socket proxy on the
Compose network allows only the container and image endpoints DockerOperator calls (create,
start, wait, logs, remove, image inspect). It is still powerful, since anyone who can start
containers can mount host paths, so the proxy listens only on the internal network and is
part of the opt-in `airflow` profile.

LocalExecutor with a one-slot `spark` pool runs one JVM at a time. That is slower than
parallel tasks but keeps the stack inside 16 GB of RAM next to Kafka and the stream.

## Great Expectations, in code, on Spark DataFrames

Expectation suites are Python objects (`spark/quality/suites.py`) validated against Spark
DataFrames read from Delta, with an ephemeral GX context. There is no GX project directory,
no stored checkpoints and no Data Docs site. The results go to `serving.pipeline_runs`, where
the Pipeline page already reads job runs. Soda Core was the alternative. GX was chosen
because it was named in the spec and its Spark support covers compound keys and
`UnexpectedRowsExpectation`, which express foreign keys as a SQL anti-join.

Severity decides what blocks. Critical expectations (keys, references, impossible values)
fail the task, and the export after it never runs. Warnings record known oddities of the
unofficial feed without blocking a refresh over a handful of rows.

Thresholds were set from profiling the real feed, with headroom. For example, 94% of stops
are inside the city box but all are inside the service area the stream uses, so the stop
suite checks the service area.

## Weather

Open-Meteo needs no key and returns past days plus a forecast in one call. The hourly table
MERGEs on the hour, so a missed run heals on the next one and a forecast hour is overwritten
by the observed value. Timestamps are tagged with Asia/Kolkata before reaching Spark: PySpark
reads naive datetimes in the machine's zone (UTC in containers), which would shift every hour
by 5h30.
