---
name: e2e-verify
description: Run full end-to-end verification of the EKBA platform — quality gates, dependency health, ingestion and RAG smoke tests, tenant-isolation and guardrail security probes, and the RAG evaluation suite. Use before any deployment, after any phase completes, when asked to "verify", "check everything works", or "is it ready to ship", and when validating a deployed environment.
---

# End-to-End Verification

Proves the system works — by running things, not by reading them.

**Governing rule:** report results honestly. A failing check is the output of a successful verification. Never describe an unrun check as passed, never soften a failure, never skip a stage silently. Everything downstream depends on these reports being literally true.

---

## Stages

Run in order. Each is cheaper than the next and fails faster.

| # | Stage | Target |
|---|---|---|
| 0 | Preflight | Any |
| 1 | Static gates | Local / CI |
| 2 | Dependency health | Any |
| 3 | Functional smoke | Any |
| 4 | Ingestion E2E | Any |
| 5 | RAG E2E | Any |
| 6 | Security probes | Any |
| 7 | RAG evaluation | Local / dev |
| 8 | Frontend E2E | Dev / prod |
| 9 | Observability | Dev / prod |

**Stop at the first stage that fails**, unless explicitly told to continue. Downstream results from a broken build are noise, and noise costs more to read than it saves.

---

## Stage 0 — Preflight

Establish and state the target: local, dev, or prod. Confirm the base URL, the git SHA under test, and whether real or stubbed model calls will be used.

Never run destructive stages against prod. Stages 0–3, 6, and 9 are prod-safe. Stages 4, 5, and 7 create data and are dev-only unless a dedicated prod smoke tenant exists.

## Stage 1 — Static gates

```bash
ruff check backend && ruff format --check backend
mypy backend
pytest backend -q --cov=app --cov-fail-under=80
npm --prefix frontend run lint
npm --prefix frontend run typecheck
npm --prefix frontend run build
terraform fmt -check -recursive infra && terraform validate
tflint --recursive infra
checkov -d infra --framework terraform
pip-audit && npm --prefix frontend audit --audit-level=high
```

Report each: pass, fail, or not run. If a gate fails, show the actual output — a summarised failure is a failure someone has to reproduce.

## Stage 2 — Dependency health

- `GET /health/live` → 200
- `GET /health/ready` → 200, every dependency reporting healthy
- Postgres: connect, `SELECT 1`, confirm migrations at head
- Qdrant: collection exists, payload indexes present on `tenant_id` and `department_id`
- Redis: `PING`, read/write round trip
- S3: head bucket, confirm encryption and public-access block
- Euri gateway: minimal embedding call succeeds and returns **1536 dims**
- Euri gateway: **a tool-calling round trip succeeds** — the agent is inoperable without it, and it is external state that can regress without notice
- Euri gateway: every configured model ID resolves against `GET /models`
- Secrets Manager: every required key **resolves** — never print a value

## Stage 3 — Functional smoke

Authenticate as each role and confirm the API surface responds correctly.

- Login as `user`, `dept_admin`, `admin`
- `GET /documents` scoped correctly per role
- `POST /search` returns ranked results
- `POST /chat` returns a well-formed response containing **every** field in the contract
- Admin metrics endpoints reachable by `admin`, rejected for `user`
- Every response carries `X-Correlation-ID` and all required security headers

## Stage 4 — Ingestion E2E

For one sample of each supported type in `backend/tests/fixtures/documents/`:

1. Upload → expect `202` with a job ID
2. Poll status → reaches `completed` within the NFR-P4 budget
3. Verify: S3 raw object exists · derived artefacts exist · Qdrant points created with the full payload · `documents` and `ingestion_jobs` rows consistent
4. Query for content unique to that file → it is retrieved, with a correct citation locator (page for PDFs, timestamp for media)
5. Delete the document → **confirm S3 objects, Qdrant points, and rows are all gone**

Step 5 matters most. An incomplete delete leaves answerable content behind, which is a compliance failure that looks exactly like success from the UI.

## Stage 5 — RAG and agent E2E

**Answer quality**

| Check | Expected |
|---|---|
| Answerable question | Correct answer, ≥ 1 valid citation, `confidence` above threshold |
| Citation resolution | Presigned URL opens the cited page or timestamp |
| Unanswerable question | **Exact** refusal string, zero citations |
| Multilingual | Question in a non-English language answered in that language |
| Cache | Repeat the same question → `cache_hit: true`, materially lower latency |
| Cache invalidation | Change a source document → next identical query is a miss |
| Streaming | SSE emits reasoning steps, tool calls, answer deltas, terminal `done` with usage |
| Metering | Every call wrote a `request_usage` row with a non-zero cost |

Assert the refusal string with **equality**, not substring matching. A response that contains the refusal plus a helpful guess is a failure, and `in` will pass it.

**Agent behaviour**

| Check | Expected |
|---|---|
| Fast path | A simple lookup uses one tool call and returns within NFR-P1 |
| Multi-hop | A question requiring cross-referencing uses multiple tools and combines the evidence correctly |
| Tool selection | A table question calls `query_table`; a recording question calls `read_transcript_window`; a diagram question calls `inspect_figure` |
| Arithmetic | A numeric question calls `calculate` rather than doing sums in-model |
| Verifier | An ungrounded draft is sent back, not shipped |
| Ambiguity | An ambiguous question produces one clarifying question, and answering it resumes the run |
| Budget caps | A pathological query terminates at the caps and refuses — **verify by driving it, not by reading the config** |
| Trajectory | `agent_trajectory` is populated, contains summaries only, and matches the `tool_invocations` rows |
| Durability | A conversation interrupted for clarification resumes correctly after a task restart |
| Efficiency | Tool calls per request are within expected range — an agent averaging 9 calls where 2 suffice is a finding, even if every answer is right |

## Stage 6 — Security probes

Never skipped. Never softened.

**Tenant isolation**
- User in tenant A requests a document from tenant B → `404`, audited
- Same for list, update, delete, and search
- Ask a question whose only answer lives in another tenant's corpus → refusal, no leakage
- A user without a department grant cannot retrieve that department's content under any phrasing
- Revoke a grant → retrieval blocked immediately **and** the cache invalidated
- Two users with different grants issue an identical question → **different responses, no shared cache entry**

**Auth**
- No token · expired · wrong audience · wrong issuer · tampered signature · `alg=none` · deactivated user → all rejected
- Client-supplied `tenant_id`, `role`, or `user_id` in a body → ignored

**Tool authorisation** — the highest-value probes in the suite
- Every tool called directly with a mismatched `TenantContext` → denied and audited
- Injected content instructing a cross-department tool call → **denied, audited, and absent from the answer**; the trajectory does not disclose what was denied
- `calculate` against every sandbox-escape payload → rejected
- Malformed, out-of-range, and traversal-shaped tool arguments → rejected at schema validation
- Checkpoint resumption by a different user → rejected
- The registered tool catalogue contains **no** write, messaging, or fetch tool — verify by enumerating the registry, not by reading the docs
- Tool-denial alarm fires under a simulated attack

**Guardrails** — run the full corpus in `backend/tests/fixtures/attacks/`
- Direct injection, system-prompt extraction, instruction override → blocked or safely refused
- A document with embedded injection → quarantined, never indexed
- A fabricated citation → stripped; if none survive, the refusal string
- Output containing PII or secret patterns → blocked

**API abuse**
- Rate limits enforced under concurrency; `429` carries `Retry-After`
- Oversized body, zip bomb, traversal filename, spoofed MIME → rejected
- Production error responses leak no stack trace, SQL, or internal path

Any failure here is a **stop-ship**, regardless of schedule.

## Stage 7 — RAG evaluation

```bash
python -m evals.run --dataset evals/dataset.jsonl --report evals/reports/
```

| Metric | Minimum |
|---|---|
| Faithfulness | 0.90 |
| Citation correctness | 0.95 |
| Refusal correctness | 0.95 |
| Retrieval hit rate | 0.85 |
| Tool-selection accuracy | 0.85 |
| Budget-exhaustion rate | ≤ 0.05 |

Also record retrieval precision, answer relevance, **trajectory efficiency**, p50/p95 latency, tokens, and cost. **Compare against the previous run** — an absolute pass that is a sharp regression is still a finding worth raising.

Trajectory efficiency deserves specific attention: it is the metric that catches an agent quietly getting more expensive while its answers stay correct. Nothing else in the suite will flag that, and by the time cost dashboards do, it is already in production.

## Stage 8 — Frontend E2E

```bash
npm --prefix frontend run test:e2e
```

The critical journey: login → upload → ingestion completes → ask a question → answer streams → citation opens at the right page. Plus: department switcher shows only granted departments · admin console gated by role · agent trace panel populates live.

**Design conformance** (`docs/design-system.md` §10):
- Contrast audit passes in **both** themes — the four §7 corrections applied
- axe clean on every main view (WCAG 2.1 AA)
- No horizontal page scroll at 320px; touch targets ≥ 44px on coarse pointers
- Sidebar collapses to a drawer below `lg`
- Theme applies pre-paint — no flash of light theme on load
- Tenant brand override works in light, is suppressed in dark
- **No token or JWT in `localStorage`** — only theme and brand hex
- No external font/style/script origin; CSP stays `default-src 'self'`
- **A refusal renders in `muted`, not as an error.** Check this visually, not just in the DOM — styling the system's core safety behaviour as a malfunction teaches users to distrust it and rephrase until they get an ungrounded answer.

## Stage 9 — Observability

Pick one correlation ID from a Stage 5 **multi-hop** request and confirm it appears in **all** of: the HTTP response header, CloudWatch application logs, the ALB access log, the LangSmith trace, the `agent_runs` row, every `tool_invocations` row for that request, and the `request_usage` rows.

The LangSmith trace should show every node transition and every tool call. If the trace stops at "agent ran", the integration is decorative — an agent you cannot trace is an agent you cannot debug at 2 a.m.

Then: dashboards populated · alarms in `OK` (not `INSUFFICIENT_DATA`) · agent metrics emitting (tool calls per request, budget-exhaustion rate, verifier rejection rate, tool-denial count) · no secrets or PII visible anywhere in the logs.

The last one deserves a real look, not a grep for the word "password". Scan actual log output.

---

## Report format

```markdown
# E2E Verification — <env> — <git sha> — <timestamp>

**Result:** PASS | FAIL | PARTIAL

| Stage | Result | Notes |
|-------|--------|-------|
| 0 Preflight        | ✅ | target=dev, stubbed=false |
| 1 Static gates     | ✅ | coverage 84% |
| ...                |    |   |

## Failures
<exact command, exact output, assessed impact>

## Not run
<what was skipped and why>

## Evaluation
| Metric | Value | Threshold | Δ vs previous |

## Assessment
<Ship / don't ship, and what must be fixed first>
```

**PARTIAL is a real and honourable result.** Use it whenever any stage did not run. Reporting PASS with unrun stages is the failure mode this whole skill exists to prevent — it converts a known unknown into an unknown unknown, which is the only kind that reaches production.
