output "cluster_arn" {
  description = "ARN of the MSK Serverless cluster."
  value       = aws_msk_serverless_cluster.this.arn
}

output "bootstrap_brokers_sasl_iam" {
  description = "Bootstrap servers for clients using SASL/IAM on port 9098."
  value       = aws_msk_serverless_cluster.this.bootstrap_brokers_sasl_iam
}

output "client_policy_json" {
  description = "IAM policy granting a client role access to the cluster and the bmtc.* topics."
  value       = data.aws_iam_policy_document.client.json
}
