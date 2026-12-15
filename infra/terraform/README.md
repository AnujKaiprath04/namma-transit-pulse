# AWS deploy (Terraform)

One EC2 instance runs the same Docker Compose stack as a laptop, with the lake in a real S3
bucket. Deploy, take screenshots, then `make tf-destroy`. Design and trade-offs:
[ADR 0009](../../docs/decisions/0009-aws-deployment.md).

```mermaid
flowchart LR
    U[Browser] -->|80 / 443| C[Caddy]
    subgraph EC2[EC2 t3.large, Ubuntu 24.04]
        C -->|/| W[Next.js]
        C -->|/api| A[FastAPI]
        SIM[Simulator] --> R{{Redpanda}}
        R --> ST[Spark stream]
        ST --> PG[(Postgres)]
        A --> PG
    end
    ST -->|instance role| S3[(S3 lake<br/>bronze / silver / gold)]
    S3 --> GL[Glue Catalog] --> ATH[Athena]
```

## What it creates

| Resource | Notes |
|---|---|
| VPC, 2 public subnets, internet gateway, S3 gateway endpoint | No NAT gateway |
| Security group | 80 and 443 open; 22 only from `ssh_cidr`, closed by default |
| EC2 instance | IMDSv2 only, encrypted gp3 root volume, user data installs Docker and starts the stack |
| IAM instance role | Read/write on the lake bucket only, plus SSM Session Manager |
| S3 bucket | Versioned, SSE-S3, public access blocked, TLS only; bronze to Glacier IR after 30 days |
| Glue database and crawler | Registers the silver and gold Delta tables for Athena |
| Budget (optional) | Email alert at 80% of `budget_usd`; set `budget_email` |
| MSK Serverless (optional) | `enable_msk = true`; see [the module](modules/msk_serverless/README.md) |

## Deploy

No local tools? The **Deploy to AWS** workflow runs these same steps from GitHub Actions:
see [../aws-bootstrap/README.md](../aws-bootstrap/README.md).

From a laptop: needs Terraform 1.7+, the AWS CLI with your own credentials, and for shell access the
[Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html).

```bash
cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars   # optional
make tf-init
make tf-plan
make tf-apply      # prints url, instance_id, ssm_session, lake_bucket
```

The instance needs about 15 minutes after apply: it installs Docker, builds the images,
downloads the GTFS feed and runs the batch before the dashboard answers. To watch:

```bash
$(terraform -chdir=infra/terraform output -raw ssm_session)
sudo tail -f /var/log/ntp-bootstrap.log
```

Then open the `url` output. Corridor and headway pages fill in after the first hourly
refresh (cron runs `make serve`; with `enable_airflow = true` the DAGs do it instead).

Register the Delta tables for Athena once the batch has run:

```bash
make tf-crawl
```

HTTPS: set `site_domain`, apply, point the domain's A record at the `public_ip` output, and
Caddy fetches a certificate on the first request.

## Lifetime

`lifetime_hours` (0, off, by default; 6 in the workflow) arms a systemd timer that powers the
instance off that many hours after each boot, and the instance's shutdown behaviour becomes
`terminate`. The bucket and network stay; `make tf-apply` brings a fresh instance back.

## Tear down

```bash
make tf-destroy
```

This deletes the bucket and its data too (`bucket_force_destroy = true`). Set it to `false`
before applying if you want to keep the lake.

## Cost

Roughly USD 0.10/hour in ap-south-1 for the instance, its public IPv4 address and the volume,
so an afternoon of screenshots costs well under a dollar. Left running for a month it is
about USD 75; set `budget_email` to get warned. Check current prices on the AWS pricing pages
before relying on these numbers. The t3 instance runs in unlimited CPU credit mode, which can
add a little under sustained load.

## Security notes

- No secret passes through Terraform: the instance generates its passwords on first boot and
  keeps them in `/opt/ntp/.env` (mode 600). No IAM access keys are created.
- The what-if panel is off (`enable_whatif = false`) so visitors cannot steer the simulator.
- Airflow, Spark UI, Postgres and Redpanda ports are not reachable from outside the instance.
  Use the `airflow_tunnel` output to reach Airflow through SSM port forwarding.

## Checks (no AWS account needed)

```bash
make tf-check   # fmt -check, init -backend=false, validate, terraform test
```

`tests/plan.tftest.hcl` plans the stack against a mocked AWS provider and asserts the
security and cost defaults. CI runs the same checks.

Commit `.terraform.lock.hcl` after your first `terraform init` so provider versions stay
pinned. For state that outlives one session, see `backend.tf.example`.
