# Deploy from GitHub Actions

Deploy the demo to your own AWS account with a button in the Actions tab. Nothing to install
on your laptop, and no AWS access keys anywhere: GitHub signs in to AWS through OpenID Connect
as a role that only this repository's `aws` environment can use. Design notes:
[ADR 0013](../../docs/decisions/0013-github-oidc-deploy.md).

You do the first four steps once. After that a deploy is two clicks.

## 1. An AWS account

Create one at [aws.amazon.com](https://aws.amazon.com/) if you have none. A fresh account used
only for this demo is safest, because the deploy role is powerful inside it (see
[What the role can do](#what-the-role-can-do)). Sign in to the console as the root user only to
turn on MFA and create an admin user for yourself (IAM Identity Center or IAM); use that user
from here on.

## 2. Create the bootstrap stack (about 2 minutes)

1. In the console, switch the region (top right) to **Asia Pacific (Mumbai) ap-south-1**, or
   whichever region you want to deploy to.
2. Open **CloudFormation**, choose **Create stack > With new resources**, then **Upload a
   template file**, and pick [`github-deploy.yaml`](github-deploy.yaml) from this folder.
3. Stack name: `namma-transit-pulse-github`. Leave the defaults, except:
   - **BudgetEmail**: your email, to be warned if the month's spend passes 80% of
     **BudgetUsd** (USD 10). It stays in AWS and never shows up in the public workflow logs.
   - **CreateOidcProvider**: `false` only if this account already has a GitHub OIDC provider.
4. Tick the box that acknowledges IAM resources, then **Submit**. When the stack shows
   `CREATE_COMPLETE`, open its **Outputs** tab.

The stack creates:

| Resource | Purpose |
|---|---|
| GitHub OIDC provider | Lets AWS trust tokens that GitHub Actions signs |
| Role `github-deploy-namma-transit-pulse` | What the workflow becomes in AWS; only `repo:AnujKaiprath04/namma-transit-pulse:environment:aws` may assume it |
| S3 bucket `namma-transit-pulse-tfstate-<account>-<region>` | Terraform state (versioned, encrypted, private, kept if the stack is deleted) |
| Budget (optional) | The email alert above |

## 3. Tell the repository where to deploy

In GitHub: **Settings > Secrets and variables > Actions > Variables > New repository
variable**, and add the stack outputs:

| Variable | Value |
|---|---|
| `AWS_DEPLOY_ROLE_ARN` | `DeployRoleArn` output |
| `TF_STATE_BUCKET` | `StateBucketName` output |
| `AWS_REGION` | `Region` output (leave it out for ap-south-1) |

These are not secrets: the role trusts only this repository's workflow, so the ARN is useless
to anyone else.

## 4. Optional: approve each deploy by hand

**Settings > Environments** shows an `aws` environment after the first run (or create it
yourself). Add yourself under **Required reviewers**, and every run waits for your click
before it touches AWS.

## Deploy

**Actions > Deploy to AWS > Run workflow**:

1. `plan` first. It shows what will be created and changes nothing.
2. `apply`. Terraform takes about 3 minutes; then the job waits until the dashboard answers,
   about 15 more minutes while the instance installs Docker, builds the images and seeds the
   data. The run's summary page shows the URL and a shell command.
3. Take the screenshots, record the GIF, show it in an interview.
4. `destroy` when you are done. This deletes the instance, the lake bucket and its data, the
   network and the Glue catalog. The bootstrap stack and its state bucket stay, ready for the
   next deploy.

`lifetime_hours` (default 6) is a safety net: the instance powers itself off and is terminated
that many hours after boot, so a forgotten demo costs nothing further for compute or disk. The
bucket and network remain until `destroy` (they cost cents). Running `apply` again brings up a
fresh instance. Use `0` to keep the instance until you destroy it.

Cost while it runs: about USD 0.10/hour in ap-south-1, so an afternoon is well under a
dollar. Check the AWS pricing pages before relying on that number.

## Shell access

The summary's `aws ssm start-session ...` command needs the AWS CLI and the Session Manager
plugin on your laptop. Without them, use **EC2 > Instances > (the instance) > Connect >
Session Manager** in the console, then `sudo tail -f /var/log/ntp-bootstrap.log`.

## What the role can do

`PowerUserAccess` (everything except IAM, Organizations and account settings), plus IAM rights
limited to roles and instance profiles named `namma-transit-pulse-*`, attaching only the two
AWS managed policies the stack uses, and passing those roles only to EC2 and Glue. Its own
name does not match that pattern, so it cannot widen its own rights. It is still a strong
role, which is why a dedicated demo account is recommended and why it trusts only one GitHub
environment of one repository. Delete the bootstrap stack to remove it.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Not authorized to perform sts:AssumeRoleWithWebIdentity` | The job did not run in the `aws` environment, or the repository name in the stack differs from this one |
| `Set the repository variables ...` | Step 3 |
| `EntityAlreadyExists` for the OIDC provider when creating the stack | Recreate it with `CreateOidcProvider = false` |
| Plan wants to replace the instance | Expected after changing `lifetime_hours` or after the instance ended itself |
| Wait step times out | Open a shell and read the bootstrap log; a failed `apply` can be re-run, and `destroy` always cleans up |
