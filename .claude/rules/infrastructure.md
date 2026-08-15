# Rules — Infrastructure (Terraform / AWS)

---

## 1. The prohibitions

These come first because they are the ones that cannot be undone.

| | |
|---|---|
| 🚫 | **`terraform destroy` — never, on any environment.** If teardown is genuinely required: print the plan, stop, ask. |
| 🚫 | **Never delete a Secrets Manager secret** — not via `delete-secret`, not via Terraform, not with `--force-delete-without-recovery`. |
| 🚫 | **Never touch a resource not tagged `Project=ekba`.** This AWS account contains other people's work. |
| 🚫 | **Never remove `prevent_destroy`** to make an apply succeed. That lifecycle rule is load-bearing. |
| 🚫 | Never `terraform state rm`, `terraform import`, or hand-edit state without explicit instruction. |
| 🚫 | Never `-auto-approve` on `apply` in prod. |
| 🚫 | Never `-target` to route around a broken plan — fix the plan. |
| 🚫 | Never commit `.tfstate`, `.tfvars` with real values, or `.terraform/`. |

### Before every apply

1. Run `terraform plan` and **read it.**
2. Check the destroy and replace lines. `-/+` means destroy-then-create — on a database, that is total data loss.
3. Confirm every affected resource carries `Project=ekba`.
4. Confirm no Secrets Manager secret is in scope.
5. If anything is unexpected — **stop and ask.** Do not "try it and see".

A plan showing an unexpected replacement of a stateful resource is a stop-work condition, not a hurdle.

---

## 2. Layout

```
infra/
  modules/
    network/ security/ database/ cache/ vector/ storage/
    compute/ auth/ secrets/ observability/ cicd/ cdn/
  envs/
    dev/   main.tf  variables.tf  terraform.tfvars  backend.tf
    prod/  main.tf  variables.tf  terraform.tfvars  backend.tf
  global/
    state/   remote-state bucket + lock table (bootstrapped once)
```

**Dev and prod are fully separate root modules with separate state.** No workspaces — workspace mistakes are silent and land in the wrong environment.

## 3. State

Remote state in S3: versioning on, SSE-KMS, public access blocked, DynamoDB locking. One key per environment. State is bootstrapped once and thereafter never destroyed.

If a lock is stuck, find out who holds it. `force-unlock` is a last resort with explicit confirmation — two concurrent applies can corrupt state permanently.

## 4. Style

- Terraform 1.9+; providers pinned with `~>`.
- `terraform fmt -recursive` before commit.
- Names: `<project>-<env>-<resource>` → `ekba-prod-api-sg`.
- Every variable typed and described; sensitive ones marked `sensitive = true`.
- Prefer modules over copy-paste; prefer explicit over clever. Terraform is read far more often than written, usually during an incident.
- No `count` for conditional resources where `for_each` works — index shifts cause spurious destroys.

## 5. Tagging (mandatory)

```hcl
provider "aws" {
  default_tags {
    tags = {
      Project     = "ekba"       # the safety boundary — never omit
      Environment = var.environment
      ManagedBy   = "terraform"
      Owner       = var.owner
    }
  }
}
```

`Project=ekba` is what makes "don't touch other infrastructure" mechanically checkable rather than a matter of care. Any resource that cannot carry tags must be documented in the module README.

## 6. Protecting stateful resources

```hcl
lifecycle {
  prevent_destroy = true
}
```

Required on: RDS instances and subnet groups · S3 buckets · **all Secrets Manager secrets** · KMS keys · ECR repositories · the remote-state bucket and lock table.

Plus: `deletion_protection = true` on RDS and the ALB · `skip_final_snapshot = false` on RDS · S3 versioning on, with MFA delete in prod.

## 7. Secrets — seed once, never overwrite, never delete

```hcl
resource "aws_secretsmanager_secret" "app" {
  name       = "ekba/${var.environment}/app"
  kms_key_id = aws_kms_key.secrets.arn
  lifecycle { prevent_destroy = true }
}

resource "aws_secretsmanager_secret_version" "app" {
  secret_id     = aws_secretsmanager_secret.app.id
  secret_string = jsonencode(var.app_secrets)   # from .env, first apply only
  lifecycle {
    ignore_changes  = [secret_string]  # a rotated value must survive the next apply
    prevent_destroy = true
  }
}
```

`ignore_changes` is what lets a value be rotated out-of-band without Terraform stamping it back to whatever was in someone's stale `.env`.

Rules: seeded once from local `.env`, which is never committed · dev and prod share values for now, per the project brief, but live in separate secrets so they can diverge without a migration · ECS reads them via task-definition `secrets` (ARN reference), so **the value never appears in the task definition, the image, or any log** · rotating is fine, deleting is not.

## 8. Network

Three tiers: public (ALB, NAT) · private-app (ECS, Qdrant) · private-data (RDS, ElastiCache).

- Data subnets have **no route to an internet gateway**.
- RDS and ElastiCache: `publicly_accessible = false`, always.
- Security groups reference other security groups, not CIDRs. No `0.0.0.0/0` ingress except ALB 443.
- VPC endpoints for S3, Secrets Manager, ECR, CloudWatch Logs, and SQS — keeps that traffic off the public internet and cuts NAT cost.
- Egress restricted to what is actually needed.

## 9. IAM

Least privilege, per service. No wildcard actions on sensitive services; scope resource ARNs including prefixes.

```hcl
# ✅
actions   = ["s3:GetObject", "s3:PutObject"]
resources = ["${aws_s3_bucket.docs.arn}/*"]

# 🚫
actions   = ["s3:*"]
resources = ["*"]
```

Separate roles for the API task, worker task, execution role, and CI. The CI role deploys — it does not administer IAM.

## 10. Compute and deployment

ECS Fargate, `CODE_DEPLOY` deployment controller, tasks in private subnets, non-root containers, no secrets in environment variables (use `secrets` with ARNs), autoscaling on CPU and request count, ALB with production and test listeners, health checks on `/health/ready`, ECR scan-on-push with a lifecycle policy.

CodeDeploy blue/green with validation hooks and auto-rollback wired to the 5xx and latency alarms. See `.claude/skills/deploy`.

## 11. Observability

Encrypted log groups with explicit retention (30 d dev, 90 d prod). Alarms per `ARCHITECTURE.md` §8, into SNS. Dashboards in code. CloudTrail on.

## 12. Validation gates

```bash
terraform fmt -check -recursive infra
terraform validate
tflint --recursive
checkov -d infra --framework terraform
terraform plan -out=tfplan && terraform show tfplan   # then actually read it
```

All green before apply. `checkov` suppressions require an inline comment justifying each one — an unexplained suppression is indistinguishable from a mistake.

## 13. Cost

Right-size for dev (single-AZ, small instances, scale-to-zero out of hours). Prod is Multi-AZ. Tag for cost allocation. Set budget alarms. NAT gateways and idle RDS instances are the usual sources of surprise bills.

## 14. Disaster recovery

RDS PITR, 7 days, with automated backups and final snapshots on. S3 versioning. Restore rehearsed at least once before launch — **an unrehearsed backup is a hypothesis, not a backup.** RTO ≤ 4 h, RPO ≤ 1 h.
