# Valkey failover verification

> **Lab retired / cleanup configuration.** The active Terraform configuration intentionally declares no lab resources. Merging the cleanup PR triggers a destroy-only reconciliation through the existing S3 backend. Save all test evidence before merge: EC2 disk, Valkey data and CloudWatch logs will be deleted. Historical setup/test instructions below are retained for reproducibility and describe the last deployed revision (`a887fe335af67745c4cdfb57245239a77ac16a40`), not the active infrastructure.

Disposable AWS sandbox to compare the original and proposed Redisson configurations via the direct primary endpoint during the **same real ElastiCache TestFailover**.

```mermaid
flowchart LR
  A["before-direct"] --> D["Primary DNS"]
  B["after-direct"] --> D
  C["Independent fresh TCP probe"] --> D
  D --> P["Valkey primary A"]
  P -. replication .-> R["Replica B"]
  D -. DNS switches after promotion .-> R
```

## What is deployed

- One Amazon Linux 2023 EC2 t3.small, public outbound only, **no inbound**. Session Manager for access; no NAT gateway or SSH key.
- Dedicated VPC, two private cache subnets in separate AZs, two-node ElastiCache Valkey replication group (cluster mode disabled, Multi-AZ/automatic failover).
- Two independent Java processes, each constructing exactly one RedissonClient. No automatic Java service restart. A separate fresh TCP/RESP SET/GET probe continuously tests the direct endpoint. All keys have TTL, all data is synthetic.
- Terraform JSON configuration is native Terraform syntax. Source is embedded in compressed EC2 user data; EC2 builds the jar with Maven. GitHub Actions separately compiles the same source and version. No external artifact hosting or container registry required.

## Configuration comparison

| Process | Path | DNS monitoring | Configuration |
|---|---|---:|---|
| before-direct | Primary endpoint | -1 | Original |
| after-direct | Primary endpoint | 5000 ms | Proposed |

Redisson 3.40.2 and Valkey 8.0 are provisional lab defaults, not verified production versions. Set REDISSON_VERSION to the actual dependency before drawing production conclusions; the Java API may need adjustment for other releases. Both variants preserve JsonJacksonCodec; both use four worker and four Netty threads to fit the lab. After uses explicit DNS monitoring and library defaults for omitted subscription settings. Verify effective settings against the real application. Plain TCP without authentication is intentional for an isolated synthetic-data lab, not suitable for production.

## Migration from the initial lab

AWS rejected managed load balancer creation for this account. This direct-only revision removes all load balancer resources, target reconciliation and related rules/policy. The existing VPC, subnets, Valkey replication group and SSM role/profile keep their Terraform addresses/configuration. Use the same S3 backend, account and region. Based on the previous partial apply, expect one EC2 creation and six obsolete resources destroyed (target group, load balancer security group, three associated security group rules, and reconciler inline IAM policy); verify the actual refreshed plan. Do not merge if it proposes changing/replacing/destroying the Valkey group or VPC. Keep existing ELB and IAM delete permissions until cleanup of those obsolete resources succeeds. This revision tests only the production-like direct endpoint; it does not verify the staging load-balancer topology.

## One-time AWS/GitHub setup (before merging)

Use a **disposable AWS account**. Do not reuse production credentials, replication group or VPC.

1. Create an existing private S3 state bucket in the selected region: block public access, enable versioning and encryption. Terraform uses S3 native locking; the state key is `valkey-failover-verification/terraform.tfstate`. The bucket is intentionally outside the lab lifecycle.
2. Use the existing IAM user `github-valkey-terraform` with programmatic access keys and `sts:AssumeRole` permission on `arn:aws:iam::134604497416:role/Valkey-GithubAction`. The role trust policy must allow that IAM user's ARN. No OIDC provider required. Do not use root credentials. The same sandbox role is used for plan, apply and destroy; IAM permissions are therefore not separated between jobs.
3. Create GitHub environments `sandbox-plan` and `sandbox-apply`. Restrict apply to main; require reviewer approval for plan on this public repository if the repository plan supports it. Only trusted same-repository PRs run cloud plan; fork PRs run offline validation only. Restrict who can push branches. Because plan and apply share a deployment-capable role, only approve trusted PR code and never expose these credentials to untrusted PRs. Separate roles are recommended outside this disposable lab.
4. In each environment (`sandbox-plan`, `sandbox-apply`), add environment secrets `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` for the authorized IAM user. Never commit keys or use shared repository-wide secrets for apply. Rotate/delete these keys after testing. Require approval before exposing credentials to PR jobs, especially on this public repository.
5. Repository Actions variables:

| Variable | Required | Purpose |
|---|---|---|
| AWS_ACCOUNT_ID | yes | Must be `134604497416` (matches the configured role) |
| TF_STATE_BUCKET | yes | Existing private state bucket |
| AWS_REGION | yes for Sydney lab | Set `ap-southeast-2`; workflow fallback is ap-northeast-1 |
| REDISSON_VERSION | no | Default 3.40.2 |

The shared role requires read/discovery permissions for EC2, ElastiCache, IAM and public SSM AMI parameters, S3 state read/write and lock access, and sandbox provisioning/deletion permissions (EC2 networking/instances, ElastiCache, named lab IAM role/profile and restricted iam:PassRole to EC2). Use a sandbox permission boundary or scoped policy, and align regional conditions with AWS_REGION. AWS may require first-use service-linked role creation. The role ARN is fixed in the workflow; AWS_PLAN_ROLE_ARN and AWS_APPLY_ROLE_ARN variables are no longer read. No access keys are committed. IAM bootstrap is manual because the workflow needs credentials and role trust before its first run.

Workflow: PR -> Java build + Python compile + Terraform validate -> Terraform plan (same repo PR); push to main -> validate -> plan -> apply. Manual apply/destroy available only on main. State is not exposed as an artifact. Review the plan before merging. Costs accrue until cleanup (two cache nodes, EC2, EBS, public IPv4 and traffic).

## CloudWatch Logs (read probes without an EC2 session)

Terraform creates `/valkey-failover-lab/probes` with seven-day retention and grants the existing EC2 role log-write access to this group. A one-time SSM State Manager association runs `infra/cloudwatch-setup.sh` on the existing client instance, installs the unified CloudWatch agent, and exports the three service journals via independent systemd exporters. No Java service restart or EC2 user-data change is required. Expected migration plan: three resources added (log group, inline IAM policy and SSM association); verify the plan before merge and stop if EC2 or Valkey is replaced. This uses the existing instance and S3 backend.

Before applying, the GitHub deployment role needs permissions to manage this log group (including tagging and retention), create/read/update/delete the SSM association for AWS-RunShellScript, and manage the named EC2 role's inline policy (already required by earlier revisions). Restrict to this sandbox account/region and resources wherever supported. The instance must be online in Systems Manager. If the association fails, inspect its execution output and the agent log at `/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log`.

In CloudWatch > Logs > Log groups > `/valkey-failover-lab/probes`, streams are `INSTANCE_ID/before-direct`, `INSTANCE_ID/after-direct` and `INSTANCE_ID/independent`. In Logs Insights, select the group and run:

```sql
fields @timestamp, @logStream, @message
| filter @message like /RESULT|INDEPENDENT_PROBE|START|CONFIG|STOP/
| sort @timestamp desc
| limit 200
```

Use embedded Java/Python UTC timestamps rather than CloudWatch collection timestamps for recovery calculations. Historical journal entries available on the instance may be uploaded at installation time; the CloudWatch timestamp is collection time, not proof of original event time. The local journal remains the authoritative fallback; exporters keep cursors to avoid routine replay, but logs can be duplicated after crashes. Check both clients and the independent stream for live entries before triggering failover. Retain AWS topology/events and actual socket-peer evidence separately. Log ingestion/storage and Logs Insights queries can incur charges; export evidence before destroying the lab (the log group is deleted by Terraform destroy).

## Run actual failover

After apply, obtain outputs from Terraform (initialize the same backend locally) or the apply job. EC2 creation success does not mean cloud-init has finished.

```bash
aws ssm start-session --target INSTANCE_ID --region ap-southeast-2
sudo cloud-init status --wait
sudo systemctl status valkey-independent valkey-before-direct valkey-after-direct --no-pager
sudo journalctl -u 'valkey-*' -o short-iso-precise --since '5 minutes ago' --no-pager
```

Wait until both Java clients have sustained successful SET/GET and the independent probe is OK for at least 60 seconds. Record UTC start timestamp. Use two SSM sessions to keep the following evidence visible:

```bash
sudo journalctl -f -u 'valkey-*' -o short-iso-precise
# In another session, actual TCP peers + PIDs, not just DNS lookup:
while true; do date -u +%FT%TZ; sudo ss -ntp '( dport = :6379 )'; sleep 2; done
```

Run from a terminal with AWS credentials authorized to test the sandbox (not from Java EC2):

```bash
bash scripts/failover.sh SANDBOX_ACCOUNT_ID ap-southeast-2
```

The script checks AWS account and the fixed lab replication group, explicitly prompts before triggering AWS TestFailover, captures request, topology and event evidence locally, then observes for five minutes. It never restarts Java or modifies production. The AWS operation is asynchronous. Verify the new primary is different, and extend observation to at least five minutes AFTER the independent probe recovers. Repeat only after the replication group is available and AWS has finished node replacement. Save journal and socket outputs before destroy.

```bash
# In SSM, substitute actual UTC time:
sudo journalctl -u 'valkey-*' --since 'YYYY-MM-DD HH:MM:SS UTC' -o short-iso-precise --no-pager
sudo systemctl show -p MainPID -p NRestarts -p ActiveEnterTimestamp valkey-before-direct valkey-after-direct
```

Export logs by saving the SSM terminal output to files. Redisson DEBUG connection logs and ss show actual peer; for direct clients verify the peer switches from old to new primary IP. TCP health alone is insufficient; independent write probes establish when the primary endpoint is writable.

## Acceptance and evidence

Use actual logs, not expected results. Proposed criteria: 60 consecutive successful SET/GET operations within a sustained recovery window, first success of the streak within 60s of infrastructure write recovery, unchanged client ID/PID, no START/STOP or restart, primary promotion confirmed. Observe baseline for five minutes after infrastructure recovery; if original also recovers, mark not reproduced, not fixed-by-proof.

| Variant | First error | Path writable UTC | First sustained success UTC | Recovery seconds | PID/client ID same | Actual outcome |
|---|---|---|---|---|---|---|
| before-direct | | | | | | |
| after-direct | | | | | | |

Recovery seconds = first success of sustained streak minus independent path's first sustained success (retain signed difference if client recovered earlier). Capture commit SHA, Redisson/Java/Valkey versions, AWS events/topology, DNS samples, Java logs, TCP peers and service restart count. If an endpoint never becomes writable, result is infrastructure failure/inconclusive for Redisson. If BEFORE and AFTER both recover, issue not reproduced under that scenario. Repeat up to three independent failovers subject to AWS limits and stable replication. This validates a production-like topology, not actual production behavior; match actual version, resolver, TLS, workload before claiming equivalence. No automatic failover on merge.

## Cleanup (active configuration)

- Export CloudWatch CSV, AWS failover events, topology and any remaining socket/PID evidence before merging the cleanup PR. Logs and synthetic cache data are intentionally destroyed; no final backup is requested.
- The active Terraform configuration has no resource declarations but keeps the AWS provider and the original S3 backend. PR plan should show **0 to add, 0 to change, 21 to destroy** if the deployed state is unchanged. Review actual addresses before merging.
- Merging triggers the normal main apply job, with a guard rejecting non-delete resource changes. The job checks that Terraform state contains no remaining resource addresses after apply. Re-running apply will not recreate the lab.
- The bootstrap S3 bucket `valkey-lab-tfstate`, IAM user `github-valkey-terraform`, deployment role `Valkey-GithubAction`, GitHub environment secrets and any service-linked roles created by AWS are outside the lab state and are not automatically deleted. Preserve them until cleanup has succeeded. Then, if dedicated to this lab and no longer needed, remove credentials and bootstrap resources separately. Do not remove shared AWS service-linked roles.
- State-empty verification covers Terraform-managed resources, not out-of-band resources. Verify EC2/ElastiCache/CloudWatch and VPC consoles for any remaining lab resources.
- To redeploy intentionally, restore the Terraform configuration and workflow from the last deployed revision in a new reviewed PR.

References: [AWS TestFailover](https://docs.aws.amazon.com/AmazonElastiCache/latest/APIReference/API_TestFailover.html), [ElastiCache Multi-AZ](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/AutoFailover.html), [Redisson config](https://redisson.pro/docs/configuration/), [S3 backend](https://developer.hashicorp.com/terraform/language/backend/s3).
