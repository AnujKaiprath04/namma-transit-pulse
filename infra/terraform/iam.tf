# The instance role is the only credential the stack uses on AWS: Spark's S3A connector finds
# it through the default credential chain (spark/common/spark_session.py). No access keys are
# created, stored or written to the instance.

data "aws_iam_policy_document" "ec2_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "instance" {
  name               = "${local.name}-instance"
  description        = "EC2 demo box: lake bucket read/write, SSM sessions"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

data "aws_iam_policy_document" "instance_lake" {
  statement {
    sid       = "ListLake"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation", "s3:ListBucketMultipartUploads"]
    resources = [aws_s3_bucket.lake.arn]
  }

  statement {
    sid = "ReadWriteLakeObjects"
    actions = [
      "s3:GetObject",
      "s3:PutObject",
      "s3:DeleteObject",
      "s3:AbortMultipartUpload",
      "s3:ListMultipartUploadParts",
    ]
    resources = ["${aws_s3_bucket.lake.arn}/*"]
  }

  dynamic "statement" {
    for_each = var.enable_glue_crawler ? [1] : []

    content {
      sid       = "RefreshCatalog"
      actions   = ["glue:StartCrawler", "glue:GetCrawler"]
      resources = [aws_glue_crawler.lake[0].arn]
    }
  }
}

resource "aws_iam_role_policy" "instance_lake" {
  name   = "lake-access"
  role   = aws_iam_role.instance.id
  policy = data.aws_iam_policy_document.instance_lake.json
}

# Shell access without an open port or a key pair: `aws ssm start-session --target <id>`.
resource "aws_iam_role_policy_attachment" "instance_ssm" {
  role       = aws_iam_role.instance.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "instance" {
  name = "${local.name}-instance"
  role = aws_iam_role.instance.name
}
