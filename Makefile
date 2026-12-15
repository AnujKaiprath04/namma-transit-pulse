# Namma Transit Pulse - developer entry points.
# Run `make help` for the list. Docker targets read settings from .env (created from
# .env.example on first use).

SHELL := /bin/bash
.DEFAULT_GOAL := help

COMPOSE   ?= docker compose
PYTHON    ?= .venv/bin/python
SPARK_RUN  = $(COMPOSE) run --rm spark python -m

.PHONY: help env venv up up-lite up-airflow up-ui down clean ps logs build \
        download seed batch bronze silver gold wards metro batch-local simulate simulate-stop \
        simulate-local simulate-dry stream stream-stop live \
        db-migrate performance export serve quality weather eta api api-stop api-local api-types \
        web web-stop web-dev web-check screenshots edge edge-stop \
        tf-init tf-check tf-plan tf-apply tf-destroy tf-output tf-crawl \
        test test-fast test-dags lint fmt typecheck

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-13s\033[0m %s\n", $$1, $$2}'

env: ## Create .env from .env.example if missing
	@test -f .env || (cp .env.example .env && echo "Created .env from .env.example")

venv: ## Create .venv (Python 3.11) with dev dependencies
	@command -v uv >/dev/null && uv venv -p 3.11 .venv && uv pip install -p .venv -r requirements-dev.txt \
		|| (python3.11 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt)

# ----------------------------------------------------------------- stack

up: env ## Start the core stack (Kafka KRaft, MinIO, Postgres)
	$(COMPOSE) up -d --wait

up-lite: env ## Start the core stack with Redpanda instead of Kafka (less RAM)
	COMPOSE_PROFILES=lite $(COMPOSE) up -d --wait

up-airflow: env build ## Start the core stack plus Airflow (http://localhost:8081); DAGs run the Spark image
	COMPOSE_PROFILES=kafka,airflow $(COMPOSE) up -d --wait

up-ui: env ## Start the core stack plus Kafka UI (http://localhost:8080)
	COMPOSE_PROFILES=kafka,ui $(COMPOSE) up -d --wait

down: ## Stop every service (all profiles), keep data volumes
	$(COMPOSE) --profile '*' down --remove-orphans

clean: ## Stop everything AND delete data volumes and the local lake (asks first)
	@read -p "Delete all Docker volumes and data/lake? [y/N] " ok && [ "$$ok" = "y" ]
	$(COMPOSE) --profile '*' down -v --remove-orphans
	rm -rf data/lake

ps: ## Show service status
	$(COMPOSE) --profile '*' ps -a

logs: ## Follow logs (make logs s=kafka)
	$(COMPOSE) logs -f $(s)

build: env ## Build the Spark job image
	$(COMPOSE) build spark

# ----------------------------------------------------------------- batch pipeline

download: env ## Download + unpack the BMTC GTFS feed into data/gtfs
	$(SPARK_RUN) jobs.download_gtfs --skip-if-exists

bronze: env ## GTFS files -> bronze Delta tables
	$(SPARK_RUN) jobs.bronze_gtfs

silver: env ## bronze -> silver (typed, cleaned, Kannada names)
	$(SPARK_RUN) jobs.silver_gtfs

gold: env ## silver -> gold network marts
	$(SPARK_RUN) jobs.gold_network

wards: env ## BBMP ward boundaries + Census population -> gold.ward_coverage (needs `make gold`)
	$(SPARK_RUN) jobs.ward_coverage

metro: env ## Namma Metro GTFS -> metro stations, lines and bus access per station (needs `make gold`)
	$(SPARK_RUN) jobs.metro_gtfs

batch: bronze silver gold wards metro ## Run bronze -> silver -> gold (+ wards, metro) on the current feed

seed: download batch ## First-time setup: download GTFS, then build every table

batch-local: ## Run the whole batch in the local venv, writing to data/lake (no Docker)
	cd spark && LAKE_ROOT=../data/lake GTFS_ZIP_PATH=../data/gtfs/bmtc.zip S3_ENDPOINT= \
		../$(PYTHON) -m jobs.download_gtfs --skip-if-exists && \
		LAKE_ROOT=../data/lake ../$(PYTHON) -m jobs.bronze_gtfs --manifest ../data/gtfs/latest.json && \
		LAKE_ROOT=../data/lake ../$(PYTHON) -m jobs.silver_gtfs && \
		LAKE_ROOT=../data/lake ../$(PYTHON) -m jobs.gold_network && \
		LAKE_ROOT=../data/lake ../$(PYTHON) -m jobs.ward_coverage && \
		LAKE_ROOT=../data/lake ../$(PYTHON) -m jobs.metro_gtfs

# ----------------------------------------------------------------- streaming

simulate: env ## Start the GPS simulator (needs `make up` and `make seed` first)
	@test -f data/gtfs/latest.json || (echo "No GTFS yet: run 'make seed' first" && exit 1)
	$(COMPOSE) up -d --build simulator
	@echo "Simulator running. Follow it with: make logs s=simulator"

simulate-stop: ## Stop the GPS simulator
	$(COMPOSE) stop simulator

simulate-local: ## Run the simulator from the venv against localhost:29092 (Ctrl+C stops)
	cd simulator && KAFKA_BOOTSTRAP_SERVERS=localhost:29092 \
		GTFS_MANIFEST=../data/gtfs/latest.json ../$(PYTHON) -m simulator.main $(ARGS)

simulate-dry: ## Print a few simulated positions as JSON (no Kafka needed)
	cd simulator && GTFS_MANIFEST=../data/gtfs/latest.json \
		../$(PYTHON) -m simulator.main --dry-run --no-pacing --ticks 1 --max-vehicles 5

stream: env ## Start the streaming job (Kafka -> Delta, Postgres live tables, alerts)
	$(COMPOSE) up -d --build stream
	@echo "Streaming job starting (about 1 min). Spark UI: http://localhost:4040"

stream-stop: ## Stop the streaming job (its checkpoints let it resume where it left off)
	$(COMPOSE) stop stream

live: up seed db-migrate export simulate stream api web ## Stack, data, simulator, stream, API, dashboard

# ----------------------------------------------------------------- serving + API

db-migrate: env ## Apply infra/postgres/init/*.sql to the running Postgres (idempotent)
	@for f in infra/postgres/init/*.sql; do \
		echo "applying $$f"; \
		$(COMPOSE) exec -T postgres sh -c 'psql -q -v ON_ERROR_STOP=1 -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"' < $$f || exit 1; \
	done

performance: env ## Rebuild gold performance marts (corridor speeds, headways) from silver GPS
	$(SPARK_RUN) jobs.gold_performance

export: env db-migrate ## Copy network + gold marts from the lake into Postgres for the API
	$(SPARK_RUN) jobs.export_serving

serve: performance export ## Refresh everything the API serves from the lake

quality: env ## Run the Great Expectations suites on silver and gold (results on the Pipeline page)
	$(SPARK_RUN) jobs.quality_checks

weather: env ## Ingest hourly Bengaluru weather from Open-Meteo into the lake
	$(SPARK_RUN) jobs.weather_ingest

eta: env db-migrate ## Time stop-to-stop segments from GPS, train the XGBoost ETA model, publish it
	$(SPARK_RUN) jobs.eta_features
	$(SPARK_RUN) jobs.train_eta

api: env ## Start the API (http://localhost:8000/docs)
	$(COMPOSE) up -d --build --wait api

api-stop: ## Stop the API
	$(COMPOSE) stop api

api-local: ## Run the API from the venv with auto-reload against localhost services
	cd api && set -a && source ../.env && set +a && POSTGRES_HOST=localhost \
		KAFKA_BOOTSTRAP_SERVERS=localhost:$${KAFKA_EXTERNAL_PORT:-29092} \
		../.venv/bin/uvicorn --factory app.main:create_app --reload --port $${API_PORT:-8000}

api-types: ## Regenerate api/openapi.json and the dashboard's TypeScript types from it
	cd api && PYTHONPATH=. ../$(PYTHON) scripts/export_openapi.py
	cd web && npm run gen:api

# ----------------------------------------------------------------- dashboard

web: env ## Start the dashboard (http://localhost:3000; needs `make api`)
	$(COMPOSE) up -d --build --wait web

web-stop: ## Stop the dashboard
	$(COMPOSE) stop web

web-dev: ## Run the dashboard with hot reload (needs Node 22 and the API on :8000)
	cd web && npm install && npm run dev

web-check: ## Dashboard lint, type check, unit tests and production build
	cd web && npm ci && npm run lint && npm run typecheck && npm test && npm run build

SHOT_URL ?= http://localhost:3000
screenshots: ## README screenshots + demo GIF into docs/media (needs `make live` running, ffmpeg)
	cd web && npm install && npx playwright install chromium && node scripts/capture.mjs $(SHOT_URL)

edge: env ## Start Caddy on :80 serving the dashboard at / and the API at /api (used on AWS)
	$(COMPOSE) up -d proxy

edge-stop: ## Stop the edge proxy
	$(COMPOSE) stop proxy

# ----------------------------------------------------------------- AWS (infra/terraform)
# Uses your own AWS credentials (AWS_PROFILE or the default chain). Nothing here runs in CI
# except tf-check, which needs no account.

TF ?= terraform -chdir=infra/terraform

tf-init: ## terraform init for the AWS deploy
	$(TF) init

tf-check: ## Terraform fmt check, validate and offline plan tests (no AWS account needed)
	$(TF) fmt -check -recursive
	$(TF) init -backend=false -input=false
	$(TF) validate
	$(TF) test

tf-plan: ## Show what `make tf-apply` would create
	$(TF) plan

tf-apply: ## Deploy to AWS (about 15 min until the dashboard is up; see the url output)
	$(TF) apply

tf-destroy: ## Delete everything the deploy created, including the lake bucket
	$(TF) destroy

tf-output: ## Print the deploy's URL, instance id, SSM command and bucket
	$(TF) output

tf-crawl: ## Register the lake's Delta tables in the Glue catalog (for Athena)
	aws glue start-crawler --region "$$($(TF) output -raw aws_region 2>/dev/null || echo ap-south-1)" \
		--name "$$($(TF) output -raw glue_crawler)"

# ----------------------------------------------------------------- quality

test: ## Run all Python tests (needs `make venv`, Java 17+; API tests need `make up`)
	set -a && source .env && set +a && POSTGRES_HOST=localhost $(PYTHON) -m pytest

test-fast: ## Run tests that do not start Spark
	$(PYTHON) -m pytest -m "not spark"

AIRFLOW_VERSION := 2.10.5
test-dags: ## DAG integrity tests in a separate venv with the same Airflow as the image
	test -x .venv-airflow/bin/python || (python3.11 -m venv .venv-airflow && \
		.venv-airflow/bin/pip install -q "apache-airflow==$(AIRFLOW_VERSION)" \
		apache-airflow-providers-docker pytest \
		--constraint https://raw.githubusercontent.com/apache/airflow/constraints-$(AIRFLOW_VERSION)/constraints-3.11.txt)
	AIRFLOW_HOME=$$(mktemp -d) .venv-airflow/bin/python -m pytest -q -p no:cacheprovider airflow/tests

lint: ## ruff lint + format check + mypy
	$(PYTHON) -m ruff check .
	$(PYTHON) -m ruff format --check .
	$(PYTHON) -m mypy spark
	$(PYTHON) -m mypy simulator
	$(PYTHON) -m mypy api

fmt: ## Auto-format and auto-fix lint
	$(PYTHON) -m ruff format .
	$(PYTHON) -m ruff check --fix .

typecheck: ## mypy only
	$(PYTHON) -m mypy spark
	$(PYTHON) -m mypy simulator
	$(PYTHON) -m mypy api
