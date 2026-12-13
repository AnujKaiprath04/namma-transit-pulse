# MSK Serverless with IAM authentication (the only auth it supports): clients sign in with
# their AWS role instead of a password, on port 9098 inside the VPC.

terraform {
  required_providers {
    aws = {
      source = "hashicorp/aws"
    }
  }
}

data "aws_partition" "current" {}
data "aws_region" "current" {}
data "aws_caller_identity" "current" {}

resource "aws_security_group" "msk" {
  name        = "${var.name}-msk"
  description = "MSK Serverless brokers: IAM-auth Kafka from client security groups only"
  vpc_id      = var.vpc_id

  tags = { Name = "${var.name}-msk" }
}

resource "aws_vpc_security_group_ingress_rule" "clients" {
  # count, not for_each: the ids are usually unknown until apply, their number is not.
  count = length(var.client_security_group_ids)

  security_group_id            = aws_security_group.msk.id
  description                  = "Kafka over TLS with IAM auth"
  ip_protocol                  = "tcp"
  from_port                    = 9098
  to_port                      = 9098
  referenced_security_group_id = var.client_security_group_ids[count.index]
}

resource "aws_msk_serverless_cluster" "this" {
  cluster_name = var.name

  vpc_config {
    subnet_ids         = var.subnet_ids
    security_group_ids = [aws_security_group.msk.id]
  }

  client_authentication {
    sasl {
      iam {
        enabled = true
      }
    }
  }
}

locals {
  arn_prefix = "arn:${data.aws_partition.current.partition}:kafka:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}"
  cluster_id = "${var.name}/${aws_msk_serverless_cluster.this.cluster_uuid}"
}

# What a producer/consumer role needs: connect, manage this project's topics, read and
# write them, and commit offsets for its consumer groups.
data "aws_iam_policy_document" "client" {
  statement {
    sid       = "Cluster"
    actions   = ["kafka-cluster:Connect", "kafka-cluster:DescribeCluster"]
    resources = [aws_msk_serverless_cluster.this.arn]
  }

  statement {
    sid = "Topics"
    actions = [
      "kafka-cluster:CreateTopic",
      "kafka-cluster:DescribeTopic",
      "kafka-cluster:AlterTopic",
      "kafka-cluster:ReadData",
      "kafka-cluster:WriteData",
    ]
    resources = ["${local.arn_prefix}:topic/${local.cluster_id}/bmtc.*"]
  }

  statement {
    sid       = "Groups"
    actions   = ["kafka-cluster:AlterGroup", "kafka-cluster:DescribeGroup"]
    resources = ["${local.arn_prefix}:group/${local.cluster_id}/*"]
  }
}
