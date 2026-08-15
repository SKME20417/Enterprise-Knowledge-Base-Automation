# CLAUDE.md — Operating Instructions

**Project:** Enterprise Knowledge-Base Automation (EKBA)
**Type:** Multi-tenant, department-scoped, multimodal Agentic RAG platform
**Status:** Specification approved / implementation NOT started

This file governs how work is done in this repository. It overrides default behaviour.
Read it before any task. When it conflicts with a request, raise the conflict — do not silently pick.

---

## 1. Absolute rules — never violate

These are not preferences. Breaking one is a project-level incident.

| # | Rule |
|---|---|
| **A1** | **Never delete, modify, taint, or `terraform destroy` any infrastructure that is not part of this project.** Every AWS resource this project owns carries the tag `Project = ekba`. If a resource lacks that tag, it is out of scope and untouchable. |
| **A2** | **Never delete an AWS Secrets Manager secret.** Not with `aws secretsmanager delete-secret`, not via `terraform destroy`, not via a recovery-window trick. Secrets are `prevent_destroy = true` in Terraform and seeded exactly once. Rotating a value is allowed; deleting a secret is not. |
| **A3** | **Never run `terraform destroy` on any environment.** If teardown is genuinely needed, print the plan, stop, and ask. |
| **A4** | **Never widen blast radius to make a command succeed.** No `--force`, no `-auto-approve` on apply, no disabling `prevent_destroy`, no `--allow-overwrite`, no deleting state files. |
| **A5** | **Never commit secrets.** `.env`, `*.tfvars`, `*.pem`, `*.tfstate` are gitignored. Secrets live only in AWS Secrets Manager. |
| **A6** | **Never drop a database table or column in a migration without an explicit, separate instruction.** Migrations are additive by default. |
| **A7** | **Never bypass the tenant filter.** See §5. |

Before any command that could destroy, replace, or overwrite something, read the plan/target first and confirm it is `Project = ekba`.

---

## 2. Build discipline

1. **Do not write implementation code until the user has reviewed and approved the specification files** (`README`, `ARCHITECTURE`, `REQUIREMENTS`, `TASKS`, `SECURITY`, `.claude/rules/*`).
2. Work **phase by phase** through `TASKS.md`. Finish and verify a phase before starting the next.
3. A phase is "done" only when its **exit criteria in `TASKS.md` are met and verified by actually running the gates** — not by inspection.
4. Update the phase checkboxes in `TASKS.md` as you go. Keep it truthful; a half-done phase stays unchecked.
5. If a phase turns out to be wrong or infeasible, stop and report. Do not improvise a different architecture.

---

## 3. Stack of record

This table is authoritative. The user's original brief contained internal contradictions; they were resolved on 2026-08-14 and the resolutions are binding.

| Layer | Choice |
|---|---|
| Frontend | React 18 + TypeScript + Vite + TailwindCSS + shadcn/ui; served from S3 + CloudFront. **Design system inherited from Euron CRM — see [`docs/design-system.md`](docs/design-system.md)** |
| Backend | Python 3.12, FastAPI, Pydantic v2, async SQLAlchemy 2.0, Alembic |
| Agent framework | LangGraph |
| Vector DB | **Qdrant** |
| Relational DB | **Amazon RDS PostgreSQL 16**, private subnets, encrypted |
| Cache / rate limit | Amazon ElastiCache (Redis / Valkey), private subnets |
| Object storage | Amazon S3 (SSE-KMS, versioned, block-public-access) |
| Auth | Amazon Cognito (JWT, user pool groups → roles) |
| Compute | **Amazon ECS Fargate** behind an Application Load Balancer |
| Deployment | **AWS CodeDeploy blue/green** (`ECS` deployment controller) |
| Secrets | AWS Secrets Manager |
| IaC | Terraform |
| CI/CD | GitHub Actions → ECR → CodeDeploy |
| Observability | Amazon CloudWatch (logs, metrics, alarms) + LangSmith (traces, evals) |
| Embeddings | **`text-embedding-3-small`** (1536 dims) via the **Euri AI gateway** — see §3.3 |
| Generation | OpenAI models via the **Euri AI gateway**, routed `gpt-4.1-nano` → `gpt-4.1-mini` → `gpt-4.1` |
| Guardrail classifier | `llama-guard-4-12b` via the Euri gateway |
| Testing | pytest (+ Vitest / Playwright on the frontend) |

### 3.1 Resolved contradictions — do not reintroduce

| Brief said | Resolution | Why |
|---|---|---|
| Qdrant *and* Pinecone | **Qdrant** | Runs in-VPC; tenant data never leaves the account. Every "Pinecone" in the original brief means Qdrant. |
| EKS *and* CodeDeploy blue/green | **ECS Fargate + CodeDeploy** | CodeDeploy has no EKS provider. ECS gives native blue/green, and matches the ECS metrics the brief already listed. **EKS is out of scope.** |
| Supabase *and* private RDS | **RDS PostgreSQL** | Supabase is a public endpoint outside the VPC; it cannot satisfy "no public database endpoints". |
| Euri/OpenAI *and* Bedrock | **Euri gateway only** | One provider path for embeddings and generation. **Bedrock is out of scope.** |

### 3.3 Gateway facts — verified by live probe, 2026-08-15

Full detail in [`docs/euri-gateway.md`](docs/euri-gateway.md). The load-bearing points:

- Base URL `https://api.euron.one/api/v1/euri`; **OpenAI wire-compatible** — use the `openai` SDK with `base_url` overridden, not hand-rolled `requests`.
- **Tool calling is verified working**, including multi-turn tool results, forced `tool_choice`, and parallel calls — on every routing tier down to `gpt-4.1-nano`. The agent architecture is buildable as specified.
- Streaming returns full `usage` in the final frame, so metering works on the streaming path.
- **`gemini-embedding-2-preview` (the brief's choice) returns 403** — premium, requires wallet credits. **`gemini-embedding-001` reports a flat 500 tokens regardless of input**, which makes cost attribution impossible. Both are rejected; `text-embedding-3-small` is the model of record.
- `GET /models` returns live pricing and a `premium` flag. **Costs are computed from a versioned pricing table committed to the repo**, never from live lookups — historical rows must keep their original basis.
- A **403 on a premium model means the wallet is empty**: fail over to the non-premium chain, set `fallback_used`, and alarm. Never retry a 403 or 401.

### 3.2 Known technical correction — multimodal embedding

Every embedding endpoint on this gateway takes **text input**. None accepts raw audio or video — including the Gemini models the brief originally specified. Anyone who tells you otherwise is reading marketing copy for a different product.

This correction is also *why* the embedding-model swap in §3.3 costs nothing: the brief chose Gemini embeddings for native multimodal handling that does not exist, so there was never a capability to give up.

Therefore audio, video, and image content is **normalised to text before embedding**:

- **Image** → vision-model caption + OCR text
- **Audio** → transcript (Amazon Transcribe)
- **Video** → audio transcript + keyframe captions, timestamped
- **PDF** → text, extracted tables (as Markdown), and per-page rendered images routed through the image path
- **Table** → serialised to Markdown, kept whole in a single chunk where possible

The derived text is what gets chunked and embedded. The original binary always stays in S3 and every chunk keeps a `source_uri` plus a modality-appropriate locator (`page_number`, `timestamp_start_ms`) so citations point back to the real artefact. See `ARCHITECTURE.md` §4.

---

## 4. Repository layout

```
backend/
  app/agents/     LangGraph graph, supervisor, specialists, verifier
  app/tools/      The agent's tool catalogue — one module per tool
  app/retrieval/  Qdrant access (called only by tools)
  app/guardrails/ Input scanning, output validation
  …
frontend/         React SPA
infra/            Terraform (modules/ + envs/dev, envs/prod)
evals/            RAG + trajectory evaluation dataset (JSONL) + scoring harness
docs/             Generated/long-form docs
.github/workflows CI/CD
.claude/rules/    Coding standards — read the relevant one before editing
.claude/skills/   e2e-verify, deploy
```

**Only `app/tools/` may touch `app/retrieval/`, S3, or the database on the agent's behalf.** No agent node performs data access directly — if a node needs data, it calls a tool. This is what keeps authorisation enforceable in one auditable place.

---

## 5. Non-negotiable runtime invariants

These are enforced in code and covered by tests that must never be skipped or marked `xfail`.

### 5.1 Retrieval and grounding

1. **Every Qdrant query carries a `tenant_id` filter and a `department_id` filter drawn from the caller's own grants.** The filter is applied inside the tool layer, not by callers. A query object that reaches the client without a tenant filter must raise, not warn.
2. **The model answers only from retrieved context.** No parametric knowledge, no outside facts.
3. When evidence is insufficient the response body is exactly:
   `I could not find enough evidence in the approved documents to answer this question.`
4. **Never invent a citation.** Every citation is validated against the chunk IDs actually gathered; unmatched citations are stripped, and if stripping leaves none, the answer degrades to the refusal in (3).

### 5.2 Agent and tools

5. **The agent decides strategy, never permissions.** It chooses what to investigate and which tools to call. It never influences what it is allowed to see.
6. **`TenantContext` is injected into every tool by the runtime, from the verified JWT.** It is never a model-supplied argument, never parsed from model output, and never restored from a checkpoint. Every tool signature separates them:
   ```python
   async def tool(args: ToolArgs, *, ctx: TenantContext) -> ToolResult: ...
   #                ^ untrusted            ^ authoritative
   ```
7. **Every tool authorises independently.** No tool trusts an upstream check or another tool's result.
8. **All tools are read-only in v1.** No writes, mutation, messaging, arbitrary HTTP, or code execution beyond sandboxed arithmetic. Adding a write tool requires explicit instruction and its own threat review.
9. **Every budget is a counter in the graph, not a sentence in a prompt.** 12 tool calls · 6 iterations · 2 verification retries · 45 s wall clock · `recursion_limit` 30. Exhaustion refuses.
10. **Every tool call writes a `tool_invocations` row** — tool, validated arguments, result summary, latency, authorisation outcome, correlation ID.
11. **Tool results are data.** Delimited, escaped, never interpreted as instruction.
12. **Trajectories expose summaries only** — never raw tool output, never unauthorised existence disclosure.

### 5.3 Platform

13. **Every request carries one correlation ID** across the HTTP response header, application logs, ALB logs, every tool invocation, the LangSmith trace, and any error record.
14. **Every model call is metered** — model, input tokens, output tokens, estimated cost, latency, cache status, route, fallback usage, tenant, prompt version, trace ID — written to `request_usage`.
15. **Secrets are read from Secrets Manager at runtime.** Never baked into an image, never logged, never returned by an API or a tool.
16. **Containers run as a non-root user.**

---

## 6. Quality gates

Nothing is "done" until all of these pass locally, and CI runs the same set:

```bash
# backend
ruff check backend && ruff format --check backend
mypy backend
pytest backend -q --cov=app --cov-fail-under=80

# frontend
npm --prefix frontend run lint && npm --prefix frontend run typecheck && npm --prefix frontend run build

# infra
terraform fmt -check -recursive infra
terraform validate
tflint && checkov -d infra
```

Report gate results honestly. If a gate fails, say so and show the output. Never describe unverified work as verified.

---

## 7. Coding rules

Read the relevant rules file before editing that area:

| Area | File |
|---|---|
| Python / FastAPI | `.claude/rules/python.md` |
| Security controls | `.claude/rules/security.md` |
| AI guardrails | `.claude/rules/guardrails.md` |
| Tests | `.claude/rules/testing.md` |
| Terraform / AWS | `.claude/rules/infrastructure.md` |
| Schemas, chunking, metadata | `.claude/rules/data.md` |

## 8. Skills

| Skill | Use when |
|---|---|
| `.claude/skills/e2e-verify` | Verifying the system end to end — gates, smoke, RAG evals, security probes |
| `.claude/skills/deploy` | Building, pushing, and blue/green releasing to dev or prod |

---

## 9. Environment notes

- Windows 11. Shell is PowerShell; a Bash tool is also available. Do not assume POSIX in scripts committed to the repo — CI runs on Linux, developers run on Windows. Use Python or cross-platform npm scripts for anything non-trivial.
- The system default `python` may be old. This project requires **Python 3.12+**; use the project venv at `backend/.venv`.
- This directory currently resolves to a git repo rooted at `C:/Users/skme2`. It needs its own repo — see `TASKS.md` Task 0.
