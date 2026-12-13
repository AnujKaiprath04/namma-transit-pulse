output "url" {
  description = "Dashboard URL (ready about 15 minutes after apply; see bootstrap_log)."
  value       = local.site_url
}

output "public_ip" {
  description = "Point site_domain's A record here when using HTTPS."
  value       = aws_instance.app.public_ip
}

output "instance_id" {
  description = "EC2 instance id."
  value       = aws_instance.app.id
}

output "lake_bucket" {
  description = "S3 bucket holding the bronze, silver and gold Delta tables."
  value       = aws_s3_bucket.lake.bucket
}

output "lake_root" {
  description = "LAKE_ROOT the jobs on the instance use."
  value       = local.lake_root
}

output "ssm_session" {
  description = "Open a shell on the instance without SSH (needs the Session Manager plugin)."
  value       = "aws ssm start-session --region ${var.aws_region} --target ${aws_instance.app.id}"
}

output "bootstrap_log" {
  description = "Follow the first-boot install from a session shell."
  value       = "sudo tail -f /var/log/ntp-bootstrap.log"
}

output "airflow_tunnel" {
  description = "Port-forward the Airflow UI to http://localhost:8081 (when enable_airflow)."
  value = var.enable_airflow ? join(" ", [
    "aws ssm start-session --region ${var.aws_region} --target ${aws_instance.app.id}",
    "--document-name AWS-StartPortForwardingSession",
    "--parameters portNumber=8081,localPortNumber=8081",
  ]) : null
}

output "glue_database" {
  description = "Glue Data Catalog database for Athena queries."
  value       = aws_glue_catalog_database.lake.name
}

output "glue_crawler" {
  description = "Crawler that registers the Delta tables (`make tf-crawl`)."
  value       = var.enable_glue_crawler ? aws_glue_crawler.lake[0].name : null
}

output "msk_bootstrap_brokers" {
  description = "MSK Serverless bootstrap servers (SASL/IAM, when enable_msk)."
  value       = var.enable_msk ? module.msk[0].bootstrap_brokers_sasl_iam : null
}

output "aws_region" {
  description = "Region of the deploy (used by `make tf-crawl`)."
  value       = var.aws_region
}
