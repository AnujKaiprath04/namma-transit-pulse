# Offline plan tests: `terraform test` with a mocked AWS provider needs no account and no
# credentials, so CI checks the security and cost defaults on every pull request.

mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  mock_data "aws_region" {
    defaults = { region = "ap-south-1" }
  }
  mock_data "aws_availability_zones" {
    defaults = { names = ["ap-south-1a", "ap-south-1b", "ap-south-1c"] }
  }
  mock_data "aws_ssm_parameter" {
    defaults = { insecure_value = "ami-0123456789abcdef0" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
}

run "defaults_are_locked_down_and_cheap" {
  command = plan

  assert {
    condition     = length(aws_vpc_security_group_ingress_rule.ssh) == 0
    error_message = "Port 22 must stay closed unless ssh_cidr is set."
  }

  assert {
    condition = toset([
      aws_vpc_security_group_ingress_rule.http.from_port,
      aws_vpc_security_group_ingress_rule.https.from_port,
    ]) == toset([80, 443])
    error_message = "Only 80 and 443 are open to the internet."
  }

  assert {
    condition     = aws_instance.app.metadata_options[0].http_tokens == "required"
    error_message = "IMDSv2 must be required."
  }

  assert {
    condition     = aws_instance.app.metadata_options[0].http_put_response_hop_limit == 2
    error_message = "Containers need hop limit 2 to use the instance role."
  }

  assert {
    condition     = aws_instance.app.root_block_device[0].encrypted
    error_message = "The root volume must be encrypted."
  }

  assert {
    condition     = aws_s3_bucket.lake.bucket == "namma-transit-pulse-lake-123456789012-ap-south-1"
    error_message = "Unexpected lake bucket name."
  }

  assert {
    condition     = aws_s3_bucket_versioning.lake.versioning_configuration[0].status == "Enabled"
    error_message = "The lake bucket must be versioned."
  }

  assert {
    condition = anytrue([
      for r in aws_s3_bucket_lifecycle_configuration.lake.rule :
      r.id == "bronze-to-glacier-ir" && one(r.transition).storage_class == "GLACIER_IR" && one(r.transition).days == 30
    ])
    error_message = "Bronze must move to Glacier Instant Retrieval after 30 days."
  }

  assert {
    condition     = aws_s3_bucket_public_access_block.lake.block_public_policy && aws_s3_bucket_public_access_block.lake.restrict_public_buckets
    error_message = "The lake bucket must block public access."
  }

  assert {
    condition     = length(module.msk) == 0 && length(aws_budgets_budget.monthly) == 0
    error_message = "Paid extras stay off by default."
  }

  assert {
    condition     = strcontains(local.user_data, "setenv S3_ENDPOINT \"\"") && strcontains(local.user_data, "setenv S3_REGION \"ap-south-1\"")
    error_message = "The instance must use real S3 through its role (empty S3_ENDPOINT, region set)."
  }

  assert {
    condition     = strcontains(local.user_data, "setenv LAKE_ROOT \"s3a://namma-transit-pulse-lake-123456789012-ap-south-1\"")
    error_message = "LAKE_ROOT must point at the lake bucket."
  }

  assert {
    condition     = strcontains(local.user_data, "setenv API_WHATIF_ENABLED \"false\"")
    error_message = "The what-if panel must be off on a public URL by default."
  }

  assert {
    # Every password line must be generated on the instance ("$(openssl rand ...)").
    condition     = !can(regex("PASSWORD \"[^$]", local.user_data)) && !strcontains(local.user_data, "AWS_SECRET")
    error_message = "No secret may be rendered into user data; the instance generates its own."
  }

  assert {
    condition     = !strcontains(local.user_data, "ntp-lifetime") && aws_instance.app.instance_initiated_shutdown_behavior == "stop"
    error_message = "lifetime_hours is off by default (a local apply keeps its instance)."
  }

  assert {
    condition     = strcontains(local.user_data, "/etc/cron.d/ntp-serve")
    error_message = "Without Airflow, cron refreshes the performance marts."
  }
}

run "ssh_opens_only_to_the_given_cidr" {
  command = plan

  variables {
    ssh_cidr = "203.0.113.7/32"
  }

  assert {
    condition     = length(aws_vpc_security_group_ingress_rule.ssh) == 1 && aws_vpc_security_group_ingress_rule.ssh[0].cidr_ipv4 == "203.0.113.7/32"
    error_message = "SSH must open to ssh_cidr only."
  }
}

run "ssh_to_the_world_is_rejected" {
  command = plan

  variables {
    ssh_cidr = "0.0.0.0/0"
  }

  expect_failures = [var.ssh_cidr]
}

run "domain_turns_on_https" {
  command = plan

  variables {
    site_domain = "transit.example.com"
  }

  assert {
    condition     = output.url == "https://transit.example.com"
    error_message = "With a domain the URL is HTTPS."
  }

  assert {
    condition     = strcontains(local.user_data, "setenv SITE_ADDRESS \"transit.example.com\"")
    error_message = "Caddy must get the domain so it can obtain a certificate."
  }
}

run "optional_extras_when_enabled" {
  command = plan

  variables {
    enable_msk     = true
    enable_airflow = true
    budget_email   = "alerts@example.com"
  }

  assert {
    condition     = length(module.msk) == 1 && length(aws_iam_role_policy.instance_msk) == 1
    error_message = "enable_msk creates the cluster and the client policy."
  }

  assert {
    condition     = length(aws_budgets_budget.monthly) == 1
    error_message = "budget_email creates the budget."
  }

  assert {
    condition     = strcontains(local.user_data, "setenv COMPOSE_PROFILES \"lite,airflow\"") && !strcontains(local.user_data, "ntp-serve")
    error_message = "With Airflow, the DAGs replace the cron refresh."
  }
}

run "lifetime_ends_the_instance" {
  command = plan

  variables {
    lifetime_hours = 6
  }

  assert {
    condition     = aws_instance.app.instance_initiated_shutdown_behavior == "terminate"
    error_message = "With lifetime_hours, a shutdown must terminate the instance (no idle disk bill)."
  }

  assert {
    condition     = strcontains(local.user_data, "OnBootSec=6h") && strcontains(local.user_data, "enable --now ntp-lifetime.timer")
    error_message = "User data must arm the lifetime timer."
  }

  assert {
    condition     = length(split("ntp-lifetime.timer", local.user_data)[0]) < length(split("apt-get update", local.user_data)[0])
    error_message = "The timer must be armed before the install starts, so a failed bootstrap still ends."
  }
}

run "lifetime_rejects_fractions" {
  command = plan

  variables {
    lifetime_hours = 1.5
  }

  expect_failures = [var.lifetime_hours]
}
