#!/bin/sh
# Create the lakehouse bucket in MinIO (idempotent) with versioning on, mirroring the
# versioned S3 bucket that Terraform creates on AWS.
set -eu

mc alias set local http://minio:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD"
mc mb --ignore-existing "local/$LAKE_BUCKET"
mc version enable "local/$LAKE_BUCKET"
mc ls local
