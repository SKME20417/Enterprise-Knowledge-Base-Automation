---
name: deploy
description: Build, push, and blue/green release EKBA to dev or prod via Terraform, ECR, and AWS CodeDeploy — including preflight checks, database migration, traffic shift, post-deploy verification, and rollback. Use when asked to deploy, release, ship, promote to prod, roll back, or apply infrastructure changes.
---

# Deployment

Blue/green release to ECS Fargate via AWS CodeDeploy.

---

## Absolute rules

| | |
|---|---|
| 🚫 | **Never `terraform destroy`.** Any environment, any reason. |
| 🚫 | **Never delete a Secrets Manager secret.** |
| 🚫 | **Never touch a resource not tagged `Project=ekba`.** |
| 🚫 | Never remove `prevent_destroy` to make an apply succeed. |
| 🚫 | Never `-auto-approve` in prod. |
| 🚫 | Never `-target` around a failing plan. |
| 🚫 | Never deploy on a red gate, a failed evaluation, or an unread plan. |
| 🚫 | Never deploy directly to prod without a successful dev deployment of the same SHA. |

**If a `terraform plan` shows a destroy or replace you did not intend — stop and ask.** A `-/+` on RDS is total data loss. There is no recovery path that does not begin with "restore from backup and explain what happened".

---

## Phase 1 — Preflight

Do not skip. Most bad deployments are preventable here, for free.

- [ ] Working tree clean; on `main` (prod) or a feature branch (dev)
- [ ] Record the exact git SHA being deployed
- [ ] CI green on that SHA
- [ ] `/e2e-verify` Stages 1–7 pass locally or in CI
- [ ] For prod: the same SHA is already running healthy in dev
- [ ] For prod: evaluation thresholds met, no regression vs the previous release
- [ ] Migrations reviewed — additive, reversible, no drops
- [ ] AWS credentials target the intended account and region
- [ ] Someone is available to watch and roll back

Confirm the environment out loud before touching anything. Deploying to the wrong environment is a two-keystroke mistake with a multi-hour recovery.

## Phase 2 — Infrastructure

```bash
cd infra/envs/<env>
terraform init
terraform fmt -check -recursive ../..
terraform validate
tflint && checkov -d ../.. --framework terraform
terraform plan -out=tfplan
terraform show tfplan          # READ IT
```

**Read the plan properly:**

| Symbol | Meaning | Action |
|---|---|---|
| `+` | Create | Expected? |
| `~` | Update in place | Safe? |
| `-/+` | **Destroy and recreate** | **On anything stateful — STOP** |
| `-` | Destroy | **STOP unless explicitly intended** |

Confirm no Secrets Manager secret, no RDS instance, no S3 bucket, and no untagged resource appears in the plan.

```bash
terraform apply tfplan         # dev: proceed. prod: require explicit approval first
```

Skip this phase entirely when only application code changed.

## Phase 3 — Build and push

```bash
docker build -f backend/Dockerfile -t $ECR/ekba-api:$SHA backend
docker build -f frontend/Dockerfile -t $ECR/ekba-web:$SHA frontend
```

Verify before pushing:
- Runs as a non-root user
- No secret in any layer (`docker history`, and scan the build context)
- Base image pinned by digest
- Image tagged with the git SHA — **never deploy `latest`**; an ambiguous tag makes rollback ambiguous too

```bash
aws ecr get-login-password | docker login --username AWS --password-stdin $ECR
docker push $ECR/ekba-api:$SHA
docker push $ECR/ekba-web:$SHA
aws ecr describe-image-scan-findings --repository-name ekba-api --image-id imageTag=$SHA
```

Critical findings block the deployment.

## Phase 4 — Migrations

Run **before** the traffic shift, as a one-shot ECS task on the new image.

```bash
aws ecs run-task --cluster ekba-<env> --task-definition ekba-<env>-migrate:$REV --launch-type FARGATE ...
```

Migrations must be **backward-compatible with the currently running version** — during a blue/green cutover, both versions talk to the same database simultaneously. A migration that breaks blue is an outage that begins the moment it applies, before any traffic has moved.

This is why migrations are additive: add a column, deploy code that writes both, backfill, then remove the old column in a *later* release. Confirm the migration succeeded before continuing.

## Phase 5 — Blue/green release

```bash
aws deploy create-deployment \
  --application-name ekba-<env> \
  --deployment-group-name ekba-<env>-dg \
  --revision file://appspec.yaml
```

What CodeDeploy does: provisions the green task set → registers it on the **test listener** → runs the `AfterAllowTestTraffic` validation hook → shifts production traffic → holds blue for the bake period → terminates blue.

Watch throughout:

```bash
aws deploy get-deployment --deployment-id $ID --query 'deploymentInfo.status'
aws cloudwatch describe-alarms --alarm-names ekba-<env>-5xx ekba-<env>-p95-latency
```

**Auto-rollback triggers** on 5xx rate, p95 latency, or a failed validation hook. Do not disable them because a deployment is "urgent" — urgency is exactly when the safety net earns its keep.

Bake time: dev 5 minutes, prod 15 minutes. Do not walk away during the bake. Traffic has moved; blue is still warm; this is the cheapest possible moment to discover a problem.

## Phase 6 — Post-deploy verification

Run `/e2e-verify` against the deployed environment — Stages 2, 3, 5, 6, and 9 at minimum.

Then confirm:
- [ ] `/health/ready` healthy on all tasks
- [ ] Error rate at or below the pre-deploy baseline
- [ ] p95 latency within NFR-P1
- [ ] No new alarms
- [ ] Correlation IDs flowing to CloudWatch and LangSmith
- [ ] `request_usage` recording new rows
- [ ] A real `/chat` request returns a cited answer
- [ ] A multi-hop request completes with a populated `agent_trajectory`
- [ ] Tool-authorisation probes pass **against the deployed build**
- [ ] An agent conversation started before the cutover resumes correctly after it
- [ ] Tenant-isolation probes still pass **against the deployed build**

The isolation and tool-authorisation probes are not redundant with CI. Configuration, IAM, and network policy differ between environments, and authorisation depends on all three.

The resumption check matters because agent state lives in the Postgres checkpointer specifically so conversations survive task replacement. If it isn't verified after a real cutover, it isn't a guarantee — it's an intention.

## Phase 7 — Rollback

Roll back on: elevated 5xx, latency regression, a failed isolation probe, a data-integrity concern, or anything you cannot explain within about ten minutes.

```bash
aws deploy stop-deployment --deployment-id $ID --auto-rollback-enabled   # mid-deploy
```

Already completed? Redeploy the previous SHA through the normal pipeline — it is already built, pushed, and proven.

**Migrations do not roll back with the code.** This is the sharp edge of the whole process. If a migration was additive and backward-compatible — as required — the old code runs fine against the new schema and rollback is clean. If someone shipped a destructive migration, rollback means restoring from PITR and accepting data loss. That constraint is the entire reason for the additive-migration rule; it stops being an abstraction the first time you need it.

Roll back first, diagnose second. Then: write the post-mortem, add a regression test for the specific failure, and fix forward through the normal gates.

---

## Environments

| | dev | prod |
|---|---|---|
| Trigger | Merge to `main` | Manual, gated |
| Approval | None | Explicit human approval |
| Evaluation gate | Warn | **Block** |
| Bake | 5 min | 15 min |
| AZs | Single | Multi-AZ |
| Terraform apply | Reviewed plan | Reviewed plan + approval |

## Secrets during deployment

Read from Secrets Manager by ARN in the task definition. **Never** passed as plain environment variables, baked into images, or printed to deployment logs.

Adding a new secret: add the key to Secrets Manager (never overwriting existing values), reference it in the task definition, deploy. Rotating: update the value, then redeploy so tasks pick it up. **Deleting a secret is prohibited** — orphaned keys are harmless; a deleted one takes an environment down and cannot be recovered after the recovery window.

## Report format

```markdown
# Deployment — <env> — <sha> — <timestamp>

**Result:** SUCCESS | ROLLED BACK | FAILED

| Phase | Result | Notes |
|-------|--------|-------|
| Preflight · Infrastructure · Build · Migrations · Release · Verification |

**Terraform:** N added, N changed, N destroyed
**Images:** ekba-api:<sha>, ekba-web:<sha>
**CodeDeploy:** <id> — <status>
**Verification:** <e2e-verify summary>

## Issues
## Rollback readiness
Previous SHA: <sha> — still in ECR: yes/no
```

Report deployments truthfully, including partial and rolled-back ones. A deployment reported as clean when it was not is how the next person debugs the wrong thing at 2 a.m.
