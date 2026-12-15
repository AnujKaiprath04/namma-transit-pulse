# ADR 0013: Deploying from GitHub Actions through OIDC

**Status:** accepted (2026-12-16)

## Context

ADR 0009 deploys with `make tf-apply` from a laptop, which needs Terraform, the AWS CLI and
long-lived AWS credentials on that laptop, and keeps the state in a local file. The demo is
deployed for an afternoon, destroyed, and deployed again before an interview, possibly from
another machine.

## Decision

A manual **Deploy to AWS** workflow (`.github/workflows/deploy.yml`) runs `plan`, `apply` or
`destroy`.

- **No stored keys.** GitHub's OIDC token is exchanged for a one-hour session of a deploy role.
  The role's trust policy accepts only `repo:<owner>/<repo>:environment:aws`, so pull requests,
  forks and other workflows cannot assume it, and the `aws` environment can require a human
  approval per run.
- **Bootstrap in CloudFormation, not Terraform.** The OIDC provider, role and state bucket must
  exist before Terraform can run in CI. A CloudFormation template uploads through the console
  with no local tools, which keeps step one free of the chicken-and-egg problem.
- **State in S3, local runs unchanged.** The workflow writes a one-line `backend "s3" {}` file
  before `terraform init`; the committed configuration still uses local state, so `make
  tf-apply` and the offline `terraform test` keep working. Locking uses S3 lock files
  (`use_lockfile`), not a DynamoDB table.
- **A lifetime on the instance.** With `lifetime_hours` set (6 in the workflow, off locally), a
  systemd timer powers the instance off that many hours after every boot and the instance's
  shutdown behaviour is `terminate`. The timer is armed before anything is installed, so a
  failed bootstrap still ends. Terminating rather than stopping leaves no disk to pay for,
  and `apply` simply recreates the instance.
- **Public logs.** The repository is public, so its workflow logs are too. The account id is
  masked, and the budget email lives in the bootstrap stack, never in a workflow variable.

## Permissions trade-off

Terraform creates IAM roles, so the deploy role must manage IAM, and a role that can create
roles can in principle grant itself more through them. The role gets `PowerUserAccess` plus IAM
rights limited to `namma-transit-pulse-*` roles and instance profiles, may attach only the two
managed policies the stack uses, may pass those roles only to EC2 and Glue, and is named
outside that pattern so it cannot edit itself. A tighter, per-service policy would be safer but
would break whenever the Terraform gains a resource type. For a demo, a dedicated AWS account
is the boundary that matters, and the guide recommends one.

## Alternatives

| Option | Why not |
|---|---|
| Access keys in repository secrets | Long-lived credentials that leak with one bad log line; AWS and GitHub both recommend OIDC instead |
| Terraform Cloud / HCP Terraform | Another account and service to explain; the S3 backend is enough for one person |
| Bootstrap with Terraform from a laptop | Brings back the local tools the workflow exists to avoid |
| Stop instead of terminate at the end of the lifetime | Leaves a 40 GB volume billing, and Postgres and Redpanda do not restart by themselves |
