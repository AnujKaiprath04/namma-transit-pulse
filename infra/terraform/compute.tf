# One EC2 instance runs the same Docker Compose stack as a laptop (ADR 0009). Its user data
# installs Docker, clones the repo, writes .env and runs the Makefile targets.

# Canonical publishes the current Ubuntu 24.04 AMI id per region in this public parameter.
data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
}

locals {
  site_address = var.site_domain == "" ? ":80" : var.site_domain
  site_url     = var.site_domain == "" ? "http://${aws_instance.app.public_dns}" : "https://${var.site_domain}"

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    repo_url         = var.repo_url
    repo_ref         = var.repo_ref
    aws_region       = var.aws_region
    lake_root        = local.lake_root
    compose_profiles = var.enable_airflow ? "lite,airflow" : "lite"
    site_address     = local.site_address
    sim_vehicles     = var.sim_vehicles
    sim_speedup      = var.sim_speedup
    enable_whatif    = var.enable_whatif
    enable_airflow   = var.enable_airflow
    lifetime_hours   = var.lifetime_hours
  })
}

resource "aws_instance" "app" {
  ami                    = data.aws_ssm_parameter.ubuntu.insecure_value
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public[0].id
  vpc_security_group_ids = [aws_security_group.app.id]
  iam_instance_profile   = aws_iam_instance_profile.instance.name
  key_name               = var.ssh_key_name

  # With lifetime_hours set, the instance's own shutdown timer terminates it (user data).
  instance_initiated_shutdown_behavior = var.lifetime_hours > 0 ? "terminate" : "stop"

  user_data                   = local.user_data
  user_data_replace_on_change = true

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required" # IMDSv2 only
    # Containers sit one network hop behind the host; they need hop limit 2 to reach the
    # metadata service and pick up the instance role.
    http_put_response_hop_limit = 2
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_volume_gb
    encrypted             = true
    delete_on_termination = true
  }

  tags = { Name = local.name }

  lifecycle {
    # A newer Ubuntu image must not replace a running demo; `terraform apply -replace` does.
    ignore_changes = [ami]
  }

  depends_on = [
    aws_route_table_association.public,
    aws_iam_role_policy.instance_lake,
    aws_s3_bucket_policy.lake,
  ]
}
