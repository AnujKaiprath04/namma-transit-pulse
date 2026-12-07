# ADR 0003: pgsty community build of MinIO for local S3

**Status:** accepted (2026-12-07)

MinIO archived its open-source repository and stopped publishing Docker images in 2025, so
`minio/minio` can no longer be pulled. Options considered: the `pgsty/minio` community build,
SeaweedFS, or compiling the last official MinIO release ourselves. We chose `pgsty/minio` and
`pgsty/mc`, pinned to release tags: it is a drop-in replacement (same server, same `mc` client,
same S3 API), so Spark's S3A config and the AWS story are unchanged. On AWS the lake lives in S3,
so this only affects local development.
