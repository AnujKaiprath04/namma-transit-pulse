# ADR 0009: Deploying to AWS

**Status:** accepted (2026-12-13)

## One EC2 instance running the same Compose stack

The goal of the deploy is a public URL for screenshots, a GIF and interviews, followed by
`terraform destroy`. The options were:

| Option | Trade-off |
|---|---|
| EKS or ECS with one service per container | Production-shaped, but a control plane, load balancer and NAT gateway cost about USD 150/month before any workload, and the task definitions would duplicate Compose |
| EMR or Glue jobs for Spark, MSK for Kafka, RDS for Postgres | Every managed piece bills by the hour whether or not anyone looks at the demo |
| **One EC2 instance running Docker Compose** | The laptop stack, unchanged; about USD 0.10/hour all-in; one box to destroy |

We run Compose on EC2. The lake moves from MinIO to a real S3 bucket, which is the one part of
the system where the managed service is both cheaper and closer to production. A small
overlay (`docker-compose.aws.yml`) drops MinIO and its init step, and an empty
`S3_ENDPOINT` makes Spark use the instance role through the default credential chain.

What this gives up, said plainly: no high availability, no autoscaling, and Kafka and Postgres
live on the instance's disk. Those are the parts a production version would move to MSK and
RDS, and `modules/msk_serverless` shows the first step of that path.

## t3.large instead of t3.medium

The spec suggests a t3.medium. Estimated from the containers in development, the steady state is Redpanda (about
1 GB), Postgres, the Spark streaming driver (2 GB heap), the simulator, the API and the Next.js
server, plus a batch Spark job every hour: about 6 GB. A t3.medium has 4 GB, so it swaps under
the batch job and the live map stutters. The default is t3.large (8 GB) with 4 GB of swap as
headroom. `instance_type = "t3.medium"` still works with Airflow off and fewer buses.

## No secrets in Terraform

Terraform state is a plain JSON file, so anything Terraform generates ends up in it. The
instance therefore generates its own Postgres, MinIO and Airflow passwords on first boot with
`openssl rand` and keeps them only in `/opt/ntp/.env` (mode 600). The user data contains no
secret, the lake is reached through the instance role, and no IAM access key is ever created.
A plan test fails if a literal password appears in the rendered user data.

## Access: SSM by default, SSH only to one IP

Port 22 is closed unless `ssh_cidr` is set, and a validation rejects `0.0.0.0/0`. Shell
access goes through SSM Session Manager, which needs only the instance role. IMDSv2 is
required, with a hop limit of 2 so containers can reach the role credentials.

## One origin through Caddy

Caddy serves the dashboard at `/` and the API, WebSocket included, at `/api`. The dashboard
is built with `NEXT_PUBLIC_API_URL=/api`, so the browser needs no CORS and no extra port. With
`site_domain` set, Caddy obtains a Let's Encrypt certificate by itself.

## Storage choices

- Versioned bucket with SSE-S3 and a bucket key, public access blocked, TLS-only policy.
- Bronze moves to **Glacier Instant Retrieval** after 30 days, not Glacier Flexible Retrieval:
  Delta must be able to read any file at any time (time travel, a silver rebuild), and
  Flexible Retrieval would make those reads fail until a restore. Objects under 128 KiB (Delta
  logs) stay in Standard, because Glacier IR bills each object as at least 128 KiB.
- Old versions expire after 30 days, since Delta overwrites and VACUUM leave many behind.
- One writer process per table and a single host, so Delta's default S3 log store is safe
  without a DynamoDB lock table.

## Glue Data Catalog

A crawler with a `delta_target` registers the silver and gold tables as native Delta tables,
so Athena can query the lake. It has no schedule and is run on demand (`make tf-crawl`), so
it costs nothing until used.

## Checks without an AWS account

CI runs `terraform fmt -check`, `validate` and `terraform test` with a mocked AWS provider.
The tests check the security and cost defaults (ports, IMDSv2, encryption, lifecycle, no
secrets in user data, paid extras off) on every pull request without credentials.
