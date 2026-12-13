variable "name" {
  description = "Cluster name (letters, digits and hyphens)."
  type        = string
}

variable "vpc_id" {
  description = "VPC the cluster's network interfaces live in."
  type        = string
}

variable "subnet_ids" {
  description = "At least two subnets in different Availability Zones."
  type        = list(string)

  validation {
    condition     = length(var.subnet_ids) >= 2
    error_message = "MSK Serverless needs subnets in at least two Availability Zones."
  }
}

variable "client_security_group_ids" {
  description = "Security groups of the producers and consumers allowed to connect."
  type        = list(string)
}
