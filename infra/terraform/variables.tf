variable "project" {
  description = "Name prefix for every resource."
  type        = string
  default     = "namma-transit-pulse"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,28}$", var.project))
    error_message = "Lowercase letters, digits and hyphens, 3 to 29 characters (it is part of the bucket name)."
  }
}

variable "aws_region" {
  description = "Region for everything. Mumbai is closest to Bengaluru."
  type        = string
  default     = "ap-south-1"
}

# ------------------------------------------------------------------ network

variable "vpc_cidr" {
  description = "CIDR of the dedicated VPC."
  type        = string
  default     = "10.42.0.0/16"
}

variable "ssh_cidr" {
  description = <<-EOT
    CIDR allowed to reach port 22, e.g. "203.0.113.7/32" (your IP). null keeps port 22 closed:
    use SSM Session Manager instead (see the ssm_session output), which needs no open port.
  EOT
  type        = string
  default     = null

  validation {
    condition     = var.ssh_cidr == null || can(cidrhost(var.ssh_cidr, 0))
    error_message = "ssh_cidr must be a CIDR such as 203.0.113.7/32."
  }

  validation {
    condition     = var.ssh_cidr == null || !contains(["0.0.0.0/0", "::/0"], coalesce(var.ssh_cidr, "x"))
    error_message = "Refusing to open SSH to the whole internet; use your own /32."
  }
}

variable "ssh_key_name" {
  description = "Existing EC2 key pair for SSH. Only useful together with ssh_cidr."
  type        = string
  default     = null
}

# ------------------------------------------------------------------ compute

variable "instance_type" {
  description = <<-EOT
    EC2 size. The full stack (Redpanda, Postgres, Spark streaming, simulator, API, dashboard)
    needs about 6 GB, so the default is t3.large; t3.medium (4 GB) works with
    enable_airflow = false and sim_vehicles <= 150, leaning on swap (ADR 0009).
  EOT
  type        = string
  default     = "t3.large"
}

variable "root_volume_gb" {
  description = "Root gp3 volume size: images (about 6 GB), GTFS, Spark scratch and swap."
  type        = number
  default     = 40

  validation {
    condition     = var.root_volume_gb >= 30
    error_message = "Use at least 30 GB; the Docker images alone take about 6 GB."
  }
}

variable "repo_url" {
  description = "Git repository the instance clones and runs."
  type        = string
  default     = "https://github.com/AnujKaiprath04/namma-transit-pulse.git"
}

variable "repo_ref" {
  description = "Branch or tag to deploy."
  type        = string
  default     = "main"
}

variable "site_domain" {
  description = <<-EOT
    Optional domain whose A record you will point at the instance. Set it and Caddy serves
    HTTPS with a Let's Encrypt certificate; leave empty for plain HTTP on the EC2 DNS name.
  EOT
  type        = string
  default     = ""
}

variable "sim_vehicles" {
  description = "Buses the simulator drives (SIM_MAX_VEHICLES)."
  type        = number
  default     = 300
}

variable "sim_speedup" {
  description = "Simulator clock speed; 5 keeps the demo map lively."
  type        = number
  default     = 5
}

variable "enable_whatif" {
  description = "Let visitors use the what-if panel (rain, breakdown, speed-up). Off on a public URL."
  type        = bool
  default     = false
}

variable "enable_airflow" {
  description = "Also run Airflow on the instance (UI via SSM port forwarding only). Needs t3.large or bigger."
  type        = bool
  default     = false
}

# ------------------------------------------------------------------ storage + catalog

variable "bronze_archive_days" {
  description = "Days before bronze objects move to S3 Glacier Instant Retrieval."
  type        = number
  default     = 30
}

variable "noncurrent_version_days" {
  description = "Days to keep old object versions (Delta rewrites files often)."
  type        = number
  default     = 30
}

variable "bucket_force_destroy" {
  description = "Let `terraform destroy` empty and delete the lake bucket. Set false to keep data."
  type        = bool
  default     = true
}

variable "glue_tables" {
  description = "Delta tables (layer/table under the lake root) the Glue crawler registers."
  type        = list(string)
  default = [
    "silver/routes",
    "silver/stops",
    "silver/trips",
    "silver/vehicle_positions",
    "silver/weather_hourly",
    "gold/route_summary",
    "gold/stop_service_frequency",
    "gold/corridor_speed_hourly",
    "gold/headway_regularity",
    "gold/route_stop_delay",
  ]
}

variable "enable_glue_crawler" {
  description = "Create the Glue crawler (free until you run it; then billed per DPU-hour)."
  type        = bool
  default     = true
}

# ------------------------------------------------------------------ optional extras

variable "enable_msk" {
  description = "Provision an MSK Serverless cluster (about USD 0.75/hour plus partitions). See modules/msk_serverless."
  type        = bool
  default     = false
}

variable "budget_email" {
  description = "Email for the monthly cost alert. Empty skips the budget."
  type        = string
  default     = ""
}

variable "budget_usd" {
  description = "Monthly budget that triggers the alert."
  type        = number
  default     = 10
}

# ------------------------------------------------------------------ cost guard

variable "lifetime_hours" {
  description = <<-EOT
    Hours after boot at which the instance shuts itself down and terminates, so a forgotten demo
    stops costing money. The bucket, network and state stay; `terraform apply` brings a fresh
    instance back and `terraform destroy` removes the rest. 0 keeps the instance until destroy.
  EOT
  type        = number
  default     = 0

  validation {
    condition     = var.lifetime_hours >= 0 && var.lifetime_hours <= 168 && floor(var.lifetime_hours) == var.lifetime_hours
    error_message = "Whole hours from 0 (off) to 168 (one week)."
  }
}
