# MSK Serverless module

Optional managed Kafka for the deploy (`enable_msk = true` in `terraform.tfvars`). It creates
the cluster with IAM authentication, a security group that admits only the given client
security groups on port 9098, and an IAM policy document (`client_policy_json`) that the root
module attaches to the EC2 instance role.

The demo box keeps using Redpanda in Compose even when this is on: the simulator, the Spark
stream and the API would need SASL/IAM client settings (the `aws-msk-iam-auth` jar for Spark,
`aws-msk-iam-sasl-signer-python` for the Python clients) to talk to MSK. The module is here to
show the production path and to price it; it costs about USD 0.75/hour while it exists.
