# Build Plan — EKBA

**Version:** 2.0 — restructured for the agentic architecture. The old Phase 7 ("Agentic RAG") is now **Phase 7 (tool layer)** and **Phase 8 (agent)**; later phases shift by one.

**Rule:** phases run in order. A phase is complete only when its exit criteria are **verified by running them**, not by inspection. Update checkboxes truthfully as work lands.

Legend — `[ ]` not started · `[~]` in progress · `[x]` done and verified

---

## Task 0 — Repository hygiene (blocking)

> ~~This directory resolves to a git repo rooted at `C:/Users/skme2`.~~ **Resolved 2026-08-15** — the project now has its own repo.

- [x] 0.1 Initialise a dedicated repo in the project directory
- [x] 0.2 Add `.gitignore` — secrets, terraform state, venv, node_modules, build output
- [x] 0.2a Add `.gitattributes` — force LF, since developers are on Windows and CI/runtime are Linux
- [x] 0.3 Add `.env.example` with every key, no real values — including the `EURI_*` block in `docs/euri-gateway.md` §7
- [ ] 0.3a **Rotate the Euri API key** that was pasted into chat during specification; it is compromised — *user action*
- [x] 0.4 Confirm `git rev-parse --show-toplevel` points at this directory
- [x] 0.5 Initial commit of the specification files (`21f00bf`, 19 files)
- [x] 0.6 Create the GitHub remote and push `main` → `SKME20417/Enterprise-Knowledge-Base-Automation`
- [ ] 0.6a Enable branch protection on `main` — require PR review, block force-push — *user action, needs repo admin*
- [ ] 0.6b **Decide repository visibility.** It is currently **public**: `SECURITY.md` publishes the full threat model and `ARCHITECTURE.md` the network topology. No credentials are exposed, but this is a map of the system's defences. Private is the safer default for an enterprise product — *user decision*

**Exit:** `git status` shows only this project's files. ✅

---

## Phase 1 — Foundations

- [x] 1.1 `backend/` — `pyproject.toml`, Python 3.12 venv, FastAPI skeleton, `app/main.py`
- [x] 1.2 Config layer: Pydantic `Settings`, env-driven, fails fast on missing required keys
- [x] 1.3 Structured JSON logging (with credential redaction) + correlation-ID middleware
- [x] 1.4 `/health/live` and `/health/ready`
- [x] 1.5 `frontend/` — Vite + React + TS + Tailwind skeleton, built to `docs/design-system.md` with the §7 contrast corrections applied
- [x] 1.6 `docker-compose.yml` — Postgres, Qdrant, Redis, LocalStack *(written; not yet started — Docker Desktop's daemon was down on this machine)*
- [x] 1.7 Tooling: `ruff`, `mypy --strict`, `pytest`, `eslint`, pre-commit hooks, cross-platform secret-scan script
- [ ] 1.7a Prettier for the frontend — **not added.** `ruff format` covers Python and ESLint covers correctness, but TS/TSX formatting is currently unenforced
- [x] 1.8 `.github/workflows/ci.yml` running every gate *(written; first real run happens on push)*
- [x] 1.9 **Euri gateway client** — `openai` SDK with `base_url` override, typed wrappers for chat and embeddings, timeouts, backoff with jitter, circuit breaker
- [x] 1.10 **Error classification** — 403 wallet → fail over to the non-premium chain + set `fallback_used`; 401/400 → no retry; 429/5xx → retry; 5xx wrapping an upstream 404 → no retry
- [x] 1.11 **Startup model validation** — every configured model resolved against `GET /models`; unknown or known-unusable IDs prevent boot
- [x] 1.12 Versioned pricing table seeded from `GET /models`, committed to the repo
- [x] 1.13 `scripts/smoke_check.py` — live gateway verification through the real client

**Exit:** ✅ **met and verified by running, 2026-08-15.**
App boots and validates 7 models against the live gateway · `/health/live` 200 with all security headers · `/health/ready` 200 with the gateway healthy · **live tool-calling round trip succeeds** (`search_knowledge_base` emitted with valid JSON args, tool result grounds the answer) · unknown model ID prevents startup · 79 tests pass, 95% coverage · ruff, ruff-format, and `mypy --strict` clean · frontend typecheck, lint, and build clean · SPA serves and proxies to the backend.
Local smoke: `11/11 passed` (`scripts/smoke_check.py`).

---

## Phase 2 — Data layer

- [x] 2.1 SQLAlchemy models — `tenants`, `departments`, `users`, `user_departments`, `documents`, `ingestion_jobs`, `conversations`, `messages`, `request_usage`, `user_feedback`, `prompt_releases`, `audit_events`
- [x] 2.2 **Agent tables** — `agent_runs`, `tool_invocations`, `agent_checkpoints`
- [x] 2.3 Alembic setup + initial migration (`1024e37cdba1`), with enum types dropped in `downgrade()`
- [x] 2.4 Composite indexes leading on `tenant_id`; Postgres RLS policies (`a1b2c3d4e5f6`) — 15 tables, 15 policies, enforced via a non-owner `ekba_app` role
- [x] 2.5 Repository layer where an unscoped query cannot be constructed; inserts are forced into the caller's tenant
- [x] 2.6 Seed script — demo tenant, 4 departments, 4 users covering every role; idempotent
- [x] 2.7 Qdrant collection bootstrap — 1536 dims, cosine, HNSW, payload indexes on `tenant_id` + `department_id`
- [x] 2.8 Redis client with connection pooling
- [x] 2.9 `TenantContext` — immutable, server-built, with UUIDv7 keys
- [x] 2.10 CI provisions a real Postgres service; DSN is env-driven for local (5433) vs CI (5432)

**Exit:** ✅ **met and verified by running, 2026-08-16.**
Migrations apply and roll back to base leaving no tables, and re-upgrade cleanly · seed runs twice with no duplicates · a repository cannot be constructed without a `TenantContext`, and a foreign-tenant read returns nothing · **RLS proven by an unfiltered raw `SELECT` returning only the caller's tenant** · RLS fails closed when no tenant is bound · `audit_events` rejects `DELETE` at the database · the app role is confirmed non-superuser (owners bypass RLS, so this is what makes the policies real).
**105 tests pass, 90% coverage; ruff, ruff-format, `mypy --strict` clean. Suite run 3× consecutively with no flakes.**

---

## Phase 3 — Authentication and authorisation

- [x] 3.1 Terraform for the Cognito user pool, client, groups, domain — `infra/modules/auth/` (**written, never applied**; no AWS resource exists. Provisioned in Phase 14)
- [x] 3.2 JWT verification — JWKS fetch and cache with rate-limited rotation, signature, `iss`, `client_id`, `token_use`, `exp`, pinned `RS256`
- [x] 3.3 `get_current_context` dependency resolving tenant, role, and grants from the DB on every request
- [x] 3.4 RBAC dependencies — `require_role`, `require_department_access`, `get_db` (tenant-bound session with RLS)
- [x] 3.5 **`TenantContext`** — immutable, built server-side (landed in Phase 2)
- [x] 3.6 Audit logging for auth events; unattributable failures go to logs, never to a guessed tenant's audit table
- [x] 3.7 Frontend Cognito PKCE flow — `frontend/src/lib/auth.ts`, tokens in module scope only
- [ ] 3.7a Wire the login UI and auth guard into the SPA — deferred to **Phase 13**; the module is unused until then
- [x] 3.8 `GET /auth/me` and `/auth/admin-check`; `WWW-Authenticate` on 401
- [x] 3.9 Postgres added to `/health/ready`
- [x] 3.10 CI job for `terraform fmt` + `validate` (Terraform CLI is **not installed locally**, so formatting was not verified on this machine)

**Exit:** ✅ **met and verified by running, 2026-08-16.**
Rejected: no token · malformed · **expired** · **wrong issuer** · **wrong audience** · ID token used as access token · **tampered signature** · tampered payload · **`alg=none`** · **HS256 confusion** (hand-crafted, since PyJWT refuses to mint one) · unknown signing key · valid token for a non-existent user · deactivated user holding a live token.
Proven: distinct failure causes return an identical client-facing message · grants and role come from the database, so a genuinely-signed token asserting extra departments or `ekba-admin` gains nothing · **revoking a grant takes effect on the next request with the same token** · JWKS is fetched once and cached · an unknown `kid` cannot amplify requests to Cognito · a JWKS outage denies rather than admits.
**128 tests pass, 90% coverage; ruff, ruff-format, `mypy --strict` clean.**

---

## Phase 4 — Storage and upload

- [ ] 4.1 Terraform S3 buckets — SSE-KMS, versioning, block public access, lifecycle rules
- [ ] 4.2 S3 client — tenant/department prefixing, presigned URLs
- [ ] 4.3 `POST /documents/upload` — size cap, content-sniff type check, filename sanitisation
- [ ] 4.4 Document + ingestion-job records
- [ ] 4.5 SQS queue + DLQ (Terraform)
- [ ] 4.6 `GET /documents`, `GET /documents/{id}`, `DELETE /documents/{id}` with ownership checks
- [ ] 4.7 Frontend upload UI with progress

**Exit:** upload returns 202 with a job ID; malicious filenames, spoofed MIME types, and oversized bodies are all rejected. **Satisfies FR-I1…I6, FR-T4.**

---

## Phase 5 — Ingestion and multimodal normalisation

- [ ] 5.1 Worker service consuming SQS with visibility-timeout handling
- [ ] 5.2 PDF parser — text, Markdown tables, per-page images
- [ ] 5.3 Office and text parsers — DOCX, PPTX, XLSX, CSV, TXT, MD, sanitised HTML
- [ ] 5.4 Image pipeline — vision captioning + OCR
- [ ] 5.5 Audio pipeline — Amazon Transcribe, timestamped
- [ ] 5.6 Video pipeline — transcript + keyframe captions
- [ ] 5.7 Structure-aware chunker (800 tokens / 120 overlap, table-preserving)
- [ ] 5.8 **Table registry** — extracted tables stored addressably so `query_table` can reach them
- [ ] 5.9 **Glossary extraction** — tenant acronyms and jargon, backing `resolve_glossary`
- [ ] 5.10 Indirect prompt-injection scanner + quarantine flow
- [ ] 5.11 Euri embedding client — `text-embedding-3-small` at 1536 dims, batched, results zipped back by `index` (never by position assumption), retry, backoff
- [ ] 5.12 Qdrant upsert with the full metadata payload
- [ ] 5.13 Job state machine, retries, DLQ, checksum dedupe, versioning
- [ ] 5.14 Cascade delete across S3, Qdrant, and Postgres

**Exit:** one file of every supported type ingests end to end and is retrievable with correct citation locators; a document containing embedded injection is quarantined, not indexed. **Satisfies FR-I7…I18.**

---

## Phase 6 — Retrieval

- [ ] 6.1 Qdrant retrieval layer where the tenant filter is structurally impossible to omit
- [ ] 6.2 Department filtering from the caller's live grants
- [ ] 6.3 Hybrid dense + sparse search with score fusion
- [ ] 6.4 Relevance thresholding and chunk grading
- [ ] 6.5 Context construction with token budgeting and deduplication
- [ ] 6.6 `POST /search`

**Exit:** a property test proves no query can reach Qdrant without both filters; a user with no grant to a department cannot retrieve its chunks under any phrasing. **Satisfies FR-T1, FR-T2, FR-Q2, FR-Q3, FR-Q12.**

---

## Phase 7 — Tool layer

The agent's only route to data. Build and secure this **before** the agent exists, so there is never a window in which a node reaches data directly.

- [ ] 7.1 Tool framework — registry, Pydantic argument schemas, `ctx: TenantContext` injected by the runtime, typed `ToolResult`, LangChain/LangGraph tool binding
- [ ] 7.2 **Authorisation decorator applied to every tool**, enforcing tenant and department independently
- [ ] 7.3 Budget accounting — per-call cost, running totals, refusal on exhaustion
- [ ] 7.4 `tool_invocations` audit write on every call, including denials
- [ ] 7.5 Retrieval tools — `search_knowledge_base`, `keyword_search`, `expand_chunk`, `fetch_document_page`, `list_documents`, `get_document_metadata`
- [ ] 7.6 Multimodal tools — `read_transcript_window`, `inspect_figure`
- [ ] 7.7 Analysis tools — `query_table`, `calculate` (**AST allow-list, never `eval`**)
- [ ] 7.8 Context tools — `resolve_glossary`, `list_accessible_departments`, `ask_clarifying_question`
- [ ] 7.9 Result delimiting and escaping — tool output can never read as instruction
- [ ] 7.10 Per-role tool availability
- [ ] 7.11 Feature flags to disable an individual tool at runtime (incident containment)

**Exit:** every tool is unit-tested **called directly with a mismatched `TenantContext` and denies**; no tool accepts an authoritative `tenant_id` from arguments; `calculate` rejects every sandbox-escape payload in the corpus; denials are audited. **Satisfies FR-G10…G18, T-AG1, T-AG2, T-AG6, T-AG10.**

---

## Phase 8 — The agent

- [ ] 8.1 `AgentState` schema; `ctx` immutable and never model-writable
- [ ] 8.2 LangGraph `StateGraph` wiring with conditional edges
- [ ] 8.3 `triage` node + **fast path** for simple lookups
- [ ] 8.4 `supervisor` node — planning, delegation, sufficiency judgement
- [ ] 8.5 Specialists — `researcher`, `media_analyst`, `table_analyst`
- [ ] 8.6 `ToolNode` dispatch with authorisation and budget enforcement
- [ ] 8.7 `synthesise` node — grounded answer with citations
- [ ] 8.8 `verifier` critic node with a bounded send-back loop
- [ ] 8.9 `clarify` node using LangGraph `interrupt()`
- [ ] 8.10 `refuse` node emitting the exact canonical string
- [ ] 8.11 **Budget enforcement in the graph** — 12 calls, 6 iterations, 2 retries, 45 s, `recursion_limit` 30
- [ ] 8.12 Model routing per node per `docs/euri-gateway.md` §4, with fallback to the non-premium chain on 403
- [ ] 8.13 Postgres checkpointer; **`ctx` re-derived from the live JWT on resume, never restored**
- [ ] 8.14 Citation validation against gathered evidence
- [ ] 8.15 Confidence computation from evidence, not self-report
- [ ] 8.16 `POST /chat` returning the full contract including `agent_trajectory`
- [ ] 8.17 SSE streaming of reasoning steps, tool calls, answer tokens, terminal `done`
- [ ] 8.18 Per-node prompt versioning via `prompt_releases`
- [ ] 8.19 `agent_runs` persistence

**Exit:** a multi-hop question demonstrably uses multiple tools and answers correctly; a simple question takes the fast path; an unanswerable question returns the exact refusal string; an ambiguous question asks for clarification; **every budget cap is proven to terminate the loop**; checkpoint resumption by a different user is rejected. **Satisfies FR-G1…G9, FR-Q1, FR-Q4…Q11, FR-Q13, FR-M3, T-AG3, T-AG5, T-AG9, T-AG11.**

---

## Phase 9 — Guardrails

- [ ] 9.1 Input validation — length caps, encoding, control characters
- [ ] 9.2 Direct prompt-injection detection (heuristics + classifier)
- [ ] 9.3 System-prompt extraction and instruction-override defences
- [ ] 9.4 Output guardrail — PII, secret leakage, unsafe HTML
- [ ] 9.5 **Trajectory guardrail** — summaries only, no raw tool output, no unauthorised existence disclosure
- [ ] 9.6 Retrieval-poisoning defences — source trust scoring, anomaly detection
- [ ] 9.7 Token-consumption caps per request and per tenant per day
- [ ] 9.8 Red-team corpus as a test fixture — **including tool-hijacking attempts**
- [ ] 9.9 Alarm on tool authorisation-denial spikes

**Exit:** every attack in the corpus is blocked or safely refused; no bypass reveals the system prompt, cross-tenant data, or causes an unauthorised tool call. **Satisfies the full threat catalogue in `SECURITY.md`.**

---

## Phase 10 — Caching, rate limiting, metering

- [ ] 10.1 Semantic cache — key construction, similarity lookup, TTL; **only verified answers cached**
- [ ] 10.2 Cache invalidation on document and grant changes
- [ ] 10.3 Redis rate limiter with the per-endpoint policies
- [ ] 10.4 `429` responses with `Retry-After`
- [ ] 10.5 Token counting and cost estimation per model
- [ ] 10.6 `request_usage` write on every model call
- [ ] 10.7 Per-tenant budget enforcement

**Exit:** two users with different grants never share a cache entry (test-proven); limits enforce correctly under concurrency; costs reconcile against gateway usage. **Satisfies FR-C1…C8, FR-O1.**

---

## Phase 11 — Observability

- [ ] 11.1 LangSmith integration — **full agent traces with every node transition and tool call**
- [ ] 11.2 CloudWatch JSON log shipping with redaction
- [ ] 11.3 Custom metrics including agent-specific ones (tool calls/request, iterations, budget-exhaustion rate, verifier rejection rate, clarification rate, fast-path ratio, per-tool latency and denials)
- [ ] 11.4 Dashboards (Terraform)
- [ ] 11.5 Alarms + SNS (Terraform), including budget-exhaustion and tool-denial spikes
- [ ] 11.6 Correlation ID verified across response, logs, `tool_invocations`, LangSmith, and ALB logs
- [ ] 11.7 `POST /feedback` forwarding to LangSmith
- [ ] 11.8 Admin metrics and **trajectory inspection** endpoints

**Exit:** one correlation ID retrieves the full story of a request — including every tool the agent called and whether it was authorised — from every system. **Satisfies FR-O2…O9.**

---

## Phase 12 — Evaluation framework

- [ ] 12.1 `evals/dataset.jsonl` — ≥ 50 records across departments and modalities, including **multi-hop**, unanswerable, ambiguous, and cross-tenant probes, with `expected_tools` where relevant
- [ ] 12.2 Answer scorers — retrieval precision, hit rate, relevance, faithfulness, citation correctness, refusal correctness
- [ ] 12.3 **Trajectory scorers** — tool-selection accuracy, trajectory efficiency, budget-exhaustion rate, clarification appropriateness
- [ ] 12.4 Latency, token, and cost measurement
- [ ] 12.5 Runner producing JSON + Markdown reports with run-over-run comparison
- [ ] 12.6 Threshold gating wired into CI
- [ ] 12.7 LangSmith dataset sync for tracked regression

**Exit:** the harness runs end to end and fails the build on a deliberately introduced regression in either answer quality **or** trajectory efficiency. **Satisfies NFR-Q5, NFR-Q7.**

---

## Phase 13 — Frontend

- [ ] 13.0 **Design system foundation** — Tailwind config with the §9 token mapping, Geist + Geist Mono via `@fontsource-variable`, 15px base, `.dark` class strategy, pre-paint theme script, **the four contrast corrections from `docs/design-system.md` §7**, and a contrast-audit script wired into CI
- [ ] 13.1 App shell — `h-14` topbar, `lg:w-60` sidebar, drawer + scrim below `lg`, routing, auth guard
- [ ] 13.2 Chat UI with streaming
- [ ] 13.3 **Live agent trace panel** — reasoning steps and tool calls as they happen
- [ ] 13.4 Inline citation markers + citation panel with presigned deep links to page/timestamp
- [ ] 13.5 **Clarifying-question UI** — the agent asks, the user answers, the run resumes
- [ ] 13.6 Document library and upload with live status
- [ ] 13.7 Department switcher
- [ ] 13.8 Admin console — users, grants, quarantine, metrics, trajectory inspection
- [ ] 13.9 Error, empty, and loading states; **refusal rendered in `muted`, never as an error**
- [ ] 13.10 Light/dark themes + per-tenant brand override (suppressed in dark)
- [ ] 13.11 Responsive pass — 320px up, no horizontal scroll, 44px touch targets, tables wrapped or stacked
- [ ] 13.12 Accessibility pass (WCAG 2.1 AA) + axe on every main view
- [ ] 13.13 Vitest unit tests + Playwright E2E

**Exit:** a user completes login → upload → ingest → ask a multi-hop question → watch the agent work → open a citation, without touching the API directly; the UI passes the §10 conformance checklist and the contrast audit in both themes. **Satisfies FR-F1…F16.**

---

## Phase 14 — Infrastructure as code

- [ ] 14.1 Terraform layout — `modules/`, `envs/dev`, `envs/prod`; S3 + DynamoDB remote state with locking
- [ ] 14.2 VPC — public, private app, private data subnets; NAT; VPC endpoints
- [ ] 14.3 Security groups, least-privilege, no `0.0.0.0/0` ingress to data tiers
- [ ] 14.4 RDS Multi-AZ — encrypted, private, PITR, no public endpoint
- [ ] 14.5 ElastiCache — private, encrypted in transit and at rest
- [ ] 14.6 Qdrant service with persistent storage
- [ ] 14.7 S3 buckets, KMS keys with rotation
- [ ] 14.8 ECR with scan-on-push and lifecycle policy
- [ ] 14.9 ECS cluster, task definitions, services (API + workers), autoscaling
- [ ] 14.10 ALB with production and test listeners
- [ ] 14.11 CloudFront + WAF for the SPA
- [ ] 14.12 Cognito (from Phase 3)
- [ ] 14.13 **Secrets Manager — seeded once from `.env`, `prevent_destroy = true`, `ignore_changes` on value**
- [ ] 14.14 IAM roles — least privilege, no wildcards
- [ ] 14.15 Tagging enforced via `default_tags`

**Exit:** `terraform plan` on a fresh dev env is clean; `tflint` and `checkov` pass; a second `apply` is a no-op; **no resource outside `Project=ekba` appears in any plan.**

---

## Phase 15 — CI/CD and blue/green

- [ ] 15.1 CI — lint, typecheck, test, coverage, `terraform validate`, `checkov`
- [ ] 15.2 Multi-stage Dockerfiles, non-root user, no secrets in layers
- [ ] 15.3 Image build and ECR push on merge to `main`
- [ ] 15.4 CodeDeploy application + deployment group, `CODE_DEPLOY` ECS controller
- [ ] 15.5 `appspec.yaml` + lifecycle validation hooks
- [ ] 15.6 Auto-rollback on 5xx and latency alarms
- [ ] 15.7 Dev pipeline — auto-deploy on merge
- [ ] 15.8 Prod pipeline — manual approval, gated on evals
- [ ] 15.9 One-shot migration task, ordered before traffic shift
- [ ] 15.10 Post-deploy smoke suite against the test listener
- [ ] 15.11 Documented rollback procedure

**Exit:** a real blue/green deployment shifts traffic with zero failed requests, an in-flight agent conversation survives the cutover, **and a deliberately broken build is automatically rolled back.** Satisfies NFR-R3, NFR-R4.

---

## Phase 16 — Hardening and launch readiness

- [ ] 16.1 Security review against every control in `SECURITY.md`, including the agent-specific checklist
- [ ] 16.2 Load test to NFR-P5; verify p95 targets on both fast and agent paths
- [ ] 16.3 Chaos checks — Qdrant down, gateway down, Redis down, a tool failing (must degrade, never fabricate)
- [ ] 16.4 Backup restore rehearsal; confirm RTO/RPO
- [ ] 16.5 Cost review — validate routing savings and **agent cost per answered query**
- [ ] 16.6 Runbooks — incident, rollback, key rotation, tenant onboarding, tool disablement
- [ ] 16.7 Final `/e2e-verify` run against prod-like infrastructure
- [ ] 16.8 Requirement traceability — every P0 mapped to a passing test

**Exit:** all P0 requirements verified; alarms tested; rollback rehearsed at least once.

---

## Standing constraints

Applies to every phase, without exception:

1. Never delete infrastructure not tagged `Project=ekba`.
2. Never delete a Secrets Manager secret.
3. Never run `terraform destroy`.
4. Never commit secrets.
5. Never add a write-capable tool without explicit instruction and a threat review.
6. Never let a tool take authorisation from a model-supplied argument.
7. Never mark a task done without running its verification.
