# The lake: one bucket, the same bronze/ silver/ gold/ layout MinIO has locally.

locals {
  # Globally unique without a random suffix, and readable in the console.
  bucket_name = "${var.project}-lake-${local.account_id}-${var.aws_region}"
  lake_root   = "s3a://${aws_s3_bucket.lake.bucket}"
}

resource "aws_s3_bucket" "lake" {
  bucket        = local.bucket_name
  force_destroy = var.bucket_force_destroy
}

resource "aws_s3_bucket_ownership_controls" "lake" {
  bucket = aws_s3_bucket.lake.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_public_access_block" "lake" {
  bucket = aws_s3_bucket.lake.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "lake" {
  bucket = aws_s3_bucket.lake.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "lake" {
  bucket = aws_s3_bucket.lake.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "lake" {
  bucket = aws_s3_bucket.lake.id

  # Bronze is the raw replay copy: rarely read after a month. Glacier *Instant Retrieval*
  # (not Flexible) keeps every object readable by Spark, so Delta time travel and a full
  # silver rebuild still work. Objects under 128 KiB (Delta logs, checkpoints) stay in
  # Standard, where Glacier IR's 128 KiB minimum would make them cost more, not less.
  rule {
    id     = "bronze-to-glacier-ir"
    status = "Enabled"

    filter {
      and {
        prefix                   = "bronze/"
        object_size_greater_than = 131072
      }
    }

    transition {
      days          = var.bronze_archive_days
      storage_class = "GLACIER_IR"
    }
  }

  # Delta overwrites and VACUUM leave many superseded versions behind in a versioned bucket.
  rule {
    id     = "expire-old-versions"
    status = "Enabled"

    filter {}

    noncurrent_version_expiration {
      noncurrent_days = var.noncurrent_version_days
    }

    expiration {
      expired_object_delete_marker = true
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.lake]
}

data "aws_iam_policy_document" "lake_bucket" {
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.lake.arn, "${aws_s3_bucket.lake.arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "lake" {
  bucket = aws_s3_bucket.lake.id
  policy = data.aws_iam_policy_document.lake_bucket.json

  depends_on = [aws_s3_bucket_public_access_block.lake]
}
