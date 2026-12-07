#!/bin/bash
# Separate database for Airflow metadata (only used with `--profile airflow`).
# Kept in the same Postgres container so the laptop runs one database server, not two.
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-SQL
    SELECT 'CREATE DATABASE airflow OWNER ${POSTGRES_USER}'
    WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'airflow')\gexec
SQL
