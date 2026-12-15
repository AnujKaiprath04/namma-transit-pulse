# Airflow

Three DAGs in [`dags/`](dags), all on IST schedules, no catch-up, one run at a time:

| DAG | Schedule | Tasks |
|---|---|---|
| `gtfs_refresh` | Mondays 03:00 | download → bronze → silver → gold_network → ward_coverage → metro → quality → export |
| `performance` | Daily 02:30 | gold_performance → eta_features → quality → export → train_eta |
| `weather` | Hourly at :05 | ingest (Open-Meteo into `bronze.weather_raw` and `silver.weather_hourly`) |

```bash
make up-airflow     # builds the Spark image, starts Airflow on http://localhost:8081
make test-dags      # DAG integrity tests in a separate venv with the image's Airflow version
```

DAGs start paused. Sign in with `AIRFLOW_ADMIN_USER` / `AIRFLOW_ADMIN_PASSWORD` from `.env`
and unpause them, or trigger one: `docker compose exec airflow-scheduler airflow dags trigger weather`.

## How a task runs

Every task is a `DockerOperator` that starts the project's Spark image with
`python -m jobs.<name>`, exactly what `make batch` runs. Airflow itself is the stock
`apache/airflow` image and never imports Spark.

- **Docker access** goes through `docker-proxy` (Tecnativa's socket proxy), which allows only
  container and image calls. The Docker socket is never mounted into Airflow.
- **Settings** reach job containers from Airflow's own environment. Passwords and keys go in
  `private_environment`, so the Airflow UI never renders them.
- **One Spark job at a time**: every task uses the `spark` pool (1 slot, created by
  `airflow-init`), which keeps a 16 GB laptop responsive.
- **Quality before export**: if a critical Great Expectations check fails, the export never
  runs and the API keeps the last good data.
- **Run history**: a DAG callback writes each run to `serving.pipeline_runs` as
  `airflow.<dag_id>`, which the dashboard's Pipeline page shows next to the quality results.

`NTP_HOST_DIR` must be the repository's absolute path on the Docker host (Compose fills it
from `$PWD`), because job containers bind-mount `<repo>/data` from the host, not from Airflow.
