# Architecture decision records

One page per decision that shaped the project: the options considered, the one chosen, and
what it costs. Newest last.

| ADR | Decision |
|---|---|
| [0001](0001-simulated-gps.md) | Simulate GPS along real GTFS shapes, because BMTC's live feed is not public |
| [0002](0002-delta-lake-medallion.md) | Delta Lake with bronze, silver and gold layers |
| [0003](0003-minio-community-build.md) | pgsty community build of MinIO for local S3 |
| [0004](0004-simulator-delay-model.md) | Simulator: schedule clock, whole routes, a control topic for what-if |
| [0005](0005-streaming-design.md) | One Kafka source, three streaming queries with separate checkpoints |
| [0006](0006-serving-layer-and-api.md) | Postgres serving copies and a FastAPI that never reads the lake per request |
| [0007](0007-dashboard.md) | Next.js, MapLibre and deck.gl; one WebSocket; animation outside React |
| [0008](0008-orchestration-and-quality.md) | Airflow runs the Spark image through a Docker socket proxy; Great Expectations before every export |
| [0009](0009-aws-deployment.md) | One EC2 instance running the same Compose stack, lake on S3, no secrets in Terraform |
| [0010](0010-eta-model.md) | XGBoost ETA model on stop-to-stop segments, timed from GPS, gated on beating a historical baseline |
| [0011](0011-ward-coverage.md) | Ward coverage from DataMeet's 2010 BBMP wards and Census 2011 population, computed in numpy without a GIS stack |
| [0012](0012-metro-first-last-mile.md) | Namma Metro as a second GTFS feed; bus access measured per station from its nearest entrance, ranked by peak buses an hour |
| [0013](0013-github-oidc-deploy.md) | Deploy from a manual GitHub workflow through OIDC (no keys), state in S3, an instance that ends itself after a set lifetime |
