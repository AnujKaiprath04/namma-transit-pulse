# Glue Data Catalog: makes the Delta tables queryable from Athena without copying them.
# The crawler reads each table's _delta_log and registers native Delta tables, so Athena
# always sees the latest snapshot. Run it after the first batch with `make tf-crawl`.

resource "aws_glue_catalog_database" "lake" {
  name        = replace("${var.project}_lake", "-", "_")
  description = "Namma Transit Pulse Delta tables (silver and gold) in ${aws_s3_bucket.lake.bucket}"
}

data "aws_iam_policy_document" "glue_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["glue.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "glue_crawler" {
  count = var.enable_glue_crawler ? 1 : 0

  name               = "${local.name}-glue-crawler"
  description        = "Glue crawler: read the lake's Delta logs, write the catalog"
  assume_role_policy = data.aws_iam_policy_document.glue_assume.json
}

resource "aws_iam_role_policy_attachment" "glue_service" {
  count = var.enable_glue_crawler ? 1 : 0

  role       = aws_iam_role.glue_crawler[0].name
  policy_arn = "arn:${local.partition}:iam::aws:policy/service-role/AWSGlueServiceRole"
}

data "aws_iam_policy_document" "glue_read_lake" {
  statement {
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.lake.arn]
  }

  statement {
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.lake.arn}/silver/*", "${aws_s3_bucket.lake.arn}/gold/*"]
  }
}

resource "aws_iam_role_policy" "glue_read_lake" {
  count = var.enable_glue_crawler ? 1 : 0

  name   = "read-lake"
  role   = aws_iam_role.glue_crawler[0].id
  policy = data.aws_iam_policy_document.glue_read_lake.json
}

resource "aws_glue_crawler" "lake" {
  count = var.enable_glue_crawler ? 1 : 0

  name          = "${local.name}-delta"
  description   = "Registers the silver and gold Delta tables (run on demand, no schedule)"
  database_name = aws_glue_catalog_database.lake.name
  role          = aws_iam_role.glue_crawler[0].arn
  table_prefix  = ""

  delta_target {
    delta_tables              = [for t in var.glue_tables : "s3://${aws_s3_bucket.lake.bucket}/${t}/"]
    create_native_delta_table = true
    write_manifest            = false
  }

  schema_change_policy {
    update_behavior = "UPDATE_IN_DATABASE"
    delete_behavior = "LOG"
  }
}
