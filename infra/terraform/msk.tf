# Optional managed Kafka. Off by default: the demo box runs Redpanda in Compose for free,
# while MSK Serverless bills about USD 0.75/hour per cluster plus partitions.

module "msk" {
  source = "./modules/msk_serverless"
  count  = var.enable_msk ? 1 : 0

  name                      = "${local.name}-kafka"
  vpc_id                    = aws_vpc.main.id
  subnet_ids                = aws_subnet.public[*].id
  client_security_group_ids = [aws_security_group.app.id]
}

# Lets the instance role produce and consume once the clients are switched to IAM auth.
resource "aws_iam_role_policy" "instance_msk" {
  count = var.enable_msk ? 1 : 0

  name   = "msk-client"
  role   = aws_iam_role.instance.id
  policy = module.msk[0].client_policy_json
}
