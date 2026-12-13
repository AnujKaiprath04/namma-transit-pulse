terraform {
  required_version = ">= 1.7" # mock_provider in tests/ needs 1.7+

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # State stays local by default: this stack lives for an afternoon of screenshots and is then
  # destroyed. backend.tf.example shows the S3 backend for a longer-lived deployment.
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project   = var.project
      ManagedBy = "terraform"
      Repo      = "github.com/AnujKaiprath04/namma-transit-pulse"
    }
  }
}

data "aws_caller_identity" "current" {}

data "aws_partition" "current" {}

locals {
  name       = var.project
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
}
