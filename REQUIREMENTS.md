# Requirements — EKBA

**Version:** 1.0 · **Date:** 2026-08-14

IDs are stable and referenced by tasks and tests. Priority: **P0** must ship in v1 · **P1** should ship in v1 · **P2** deferred.

---

## 1. Functional requirements

### 1.1 Authentication and identity

| ID | Requirement | Pri |
|---|---|---|
| FR-A1 | Users authenticate via Amazon Cognito using the Authorization Code flow with PKCE | P0 |
| FR-A2 | The API verifies every JWT's signature against the Cognito JWKS, with keys cached and refreshed on rotation | P0 |
| FR-A3 | The API verifies `iss`, `aud`/`client_id`, `token_use`, and `exp` on every request | P0 |
| FR-A4 | Roles derive from Cognito groups: `user`, `dept_admin`, `admin` | P0 |
| FR-A5 | `tenant_id` and department grants are re-resolved server-side from the database each request; JWT claims alone are never trusted for authorisation | P0 |
| FR-A6 | Refresh-token rotation is enabled; access tokens live ≤ 1 hour | P0 |
| FR-A7 | Authentication failures are logged to `audit_events` with correlation ID and source IP | P0 |

### 1.2 Tenancy and access control

| ID | Requirement | Pri |
|---|---|---|
| FR-T1 | Every vector query applies a `tenant_id` filter; a query built without one raises before reaching Qdrant | P0 |
| FR-T2 | Every vector query applies a `department_id` filter restricted to the caller's granted departments | P0 |
| FR-T3 | Every tenant-scoped SQL query filters on `tenant_id`; RLS is enabled as defence in depth | P0 |
| FR-T4 | Document deletion requires ownership or `dept_admin` over that document's department | P0 |
| FR-T5 | Admins may read operational metrics for their own tenant only | P0 |
| FR-T6 | Cross-tenant access attempts are rejected, audited, and rate-limit-penalised | P0 |
| FR-T7 | Admins can grant and revoke department access; revocation invalidates affected cache entries | P0 |

### 1.3 Document ingestion

| ID | Requirement | Pri |
|---|---|---|
| FR-I1 | Accept PDF, DOCX, PPTX, XLSX, CSV, TXT, MD, HTML, PNG, JPG, MP3, WAV, M4A, MP4, MOV | P0 |
| FR-I2 | File type is verified by content sniffing, not by extension or client-supplied MIME | P0 |
| FR-I3 | Filenames are sanitised against traversal, null bytes, control characters, and RTL-override spoofing | P0 |
| FR-I4 | Raw files are stored in S3 under a `tenant/department/document` prefix, versioned and SSE-KMS encrypted | P0 |
| FR-I5 | Upload returns `202` with a job ID; ingestion is asynchronous | P0 |
| FR-I6 | Ingestion status is queryable, exposing state, progress, and error detail | P0 |
| FR-I7 | PDFs yield text, Markdown tables, and per-page images | P0 |
| FR-I8 | Images yield vision-model captions plus OCR text | P0 |
| FR-I9 | Audio yields a timestamped transcript | P0 |
| FR-I10 | Video yields an audio transcript interleaved with timestamped keyframe captions | P1 |
| FR-I11 | Tables are preserved as units; when split, headers repeat in every fragment | P0 |
| FR-I12 | Content is scanned for indirect prompt injection before embedding; flagged content is quarantined for admin review | P0 |
| FR-I13 | Chunks carry the full metadata payload in `ARCHITECTURE.md` §4.3 | P0 |
| FR-I14 | Re-uploading an identical checksum is a no-op; changed content creates a new `document_version` | P0 |
| FR-I15 | Failed jobs retry with exponential backoff up to 3 times, then land in a DLQ and alarm | P0 |
| FR-I16 | Deleting a document removes its S3 objects, vectors, and rows within 60 seconds | P0 |
| FR-I17 | Extracted tables are stored addressably so `query_table` can reach them by `table_id` | P0 |
| FR-I18 | Tenant-specific acronyms and jargon are extracted into a glossary backing `resolve_glossary` | P1 |

### 1.4 Agent behaviour

| ID | Requirement | Pri |
|---|---|---|
| FR-G1 | The query path is a LangGraph agent that autonomously plans its investigation and selects tools | P0 |
| FR-G2 | A `triage` step routes simple lookups to a single-retrieval fast path, bypassing the agent loop | P0 |
| FR-G3 | A `supervisor` node plans, delegates to specialists, and judges evidence sufficiency | P0 |
| FR-G4 | Specialist nodes exist for research, multimodal analysis, and table/numeric analysis | P0 |
| FR-G5 | A `verifier` critic checks grounding and citations, and may send back for more evidence | P0 |
| FR-G6 | On an ambiguous question the agent asks one clarifying question and ends the turn | P1 |
| FR-G7 | Agent state is checkpointed to Postgres; conversations are resumable across task replacement | P0 |
| FR-G8 | On resume, `TenantContext` is re-derived from the live JWT and never restored from the checkpoint | P0 |
| FR-G9 | The response includes `agent_trajectory`, `tool_calls_made`, and `iterations` | P0 |
| FR-G10 | Budgets are enforced by counters in the graph: 12 tool calls, 6 iterations, 2 verification retries, 45 s wall clock, `recursion_limit` 30 | P0 |
| FR-G11 | Budget exhaustion produces the canonical refusal, never a partial or ungrounded answer | P0 |

### 1.5 Tools

| ID | Requirement | Pri |
|---|---|---|
| FR-G12 | Tools are the agent's only route to data; no agent node accesses Qdrant, S3, or the database directly | P0 |
| FR-G13 | `TenantContext` is injected into every tool by the runtime and is never a model-supplied argument | P0 |
| FR-G14 | Every tool enforces tenant and department authorisation independently, trusting no upstream check | P0 |
| FR-G15 | Every tool validates arguments against a Pydantic schema with bounded ranges and typed identifiers | P0 |
| FR-G16 | All tools are read-only in v1; no write, mutation, messaging, web-fetch, or code-execution tool is registered | P0 |
| FR-G17 | Every tool call — including denials — writes a `tool_invocations` row with tool, validated arguments, result summary, latency, authorisation outcome, and correlation ID | P0 |
| FR-G18 | Tool results are delimited and escaped so they cannot be interpreted as instructions | P0 |
| FR-G19 | Retrieval tools: `search_knowledge_base`, `keyword_search`, `expand_chunk`, `fetch_document_page`, `list_documents`, `get_document_metadata` | P0 |
| FR-G20 | Multimodal tools: `read_transcript_window`, `inspect_figure` | P0 |
| FR-G21 | Analysis tools: `query_table`, and `calculate` implemented as a numeric AST allow-list — never `eval` | P0 |
| FR-G22 | Context tools: `resolve_glossary`, `list_accessible_departments`, `ask_clarifying_question` | P1 |
| FR-G23 | Tool availability varies by role, but no role widens the data boundary defined by the grant table | P0 |
| FR-G24 | Individual tools can be disabled at runtime by feature flag for incident containment | P1 |

### 1.6 Query and retrieval

| ID | Requirement | Pri |
|---|---|---|
| FR-Q1 | `POST /chat` accepts a question in any language and answers in the question's language | P0 |
| FR-Q2 | Retrieval is hybrid — dense plus sparse — with score fusion | P1 |
| FR-Q3 | Chunks below the relevance threshold are discarded before context construction | P0 |
| FR-Q4 | Weak retrieval causes the agent to reformulate and re-investigate, within the budgets in FR-G10 | P0 |
| FR-Q5 | Answers derive strictly from retrieved context; no parametric knowledge | P0 |
| FR-Q6 | Insufficient evidence produces exactly: `I could not find enough evidence in the approved documents to answer this question.` | P0 |
| FR-Q7 | Every citation is validated against chunk IDs actually gathered by tools; unmatched citations are stripped | P0 |
| FR-Q8 | If citation stripping leaves none, the response degrades to FR-Q6 | P0 |
| FR-Q9 | The response contains every field in `ARCHITECTURE.md` §5.4 | P0 |
| FR-Q10 | Citations resolve to a presigned S3 URL deep-linked to page or timestamp | P0 |
| FR-Q11 | Answers stream token-by-token via SSE, terminated by a `done` event carrying usage | P1 |
| FR-Q12 | `POST /search` returns ranked chunks without generation | P1 |
| FR-Q13 | Conversation history is persisted and resumable | P1 |
| FR-Q14 | `confidence` is computed from retrieval scores, evidence agreement, citation coverage, and verifier verdict — never self-reported by the model | P0 |
| FR-Q15 | A multi-hop question is answered by combining evidence gathered across multiple tool calls | P0 |

### 1.7 Caching and rate limiting

| ID | Requirement | Pri |
|---|---|---|
| FR-C1 | Semantic answer cache in Redis, keyed per `ARCHITECTURE.md` §5.3 | P0 |
| FR-C2 | The cache key includes the caller's granted department set, so differing permissions cannot share an entry | P0 |
| FR-C3 | Document add, update, or delete invalidates affected cache entries | P0 |
| FR-C4 | `cache_hit` is reported on every response | P0 |
| FR-C5 | Rate limits: `/chat` 20/min, `/search` 40/min, `/documents/upload` 5/min — per user | P0 |
| FR-C6 | Unauthenticated endpoints are limited per IP | P0 |
| FR-C7 | Exceeding a limit returns `429` with `Retry-After` | P0 |
| FR-C8 | Per-tenant daily token budgets are enforced, with an alarm at 80 % | P1 |

### 1.8 Observability and metering

| ID | Requirement | Pri |
|---|---|---|
| FR-O1 | Every model call writes a `request_usage` row with model, input/output tokens, estimated cost, latency, cache status, route, fallback usage, tenant, prompt version, and trace ID | P0 |
| FR-O1a | Cost is computed from a versioned pricing table committed to the repo; historical rows retain their original pricing version | P0 |
| FR-O1b | Any model adopted must report `usage` that varies with input size; flat or absent token accounting disqualifies it | P0 |
| FR-O2 | One correlation ID spans HTTP response, application logs, ALB logs, every `tool_invocations` row, LangSmith trace, and error records | P0 |
| FR-O3 | Logs are structured JSON to CloudWatch, with no secrets or PII in message bodies | P0 |
| FR-O4 | LangSmith traces cover every agent node transition and tool call, prompt version per node, retrieved document IDs, routing, latency, and tokens | P0 |
| FR-O4a | Agent metrics are emitted: tool calls per request, iterations, budget-exhaustion rate, verifier rejection rate, clarification rate, fast-path ratio, per-tool latency and denial count | P0 |
| FR-O4b | Alarms exist for budget-exhaustion spikes and tool authorisation-denial spikes | P0 |
| FR-O5 | CloudWatch dashboards cover the metric list in `ARCHITECTURE.md` §8 | P0 |
| FR-O6 | Alarms exist for unhealthy targets, 5xx rate, p95 latency, deployment failure, and DB connection pressure | P0 |
| FR-O7 | Users can submit per-answer feedback, forwarded to LangSmith | P1 |
| FR-O8 | Admins can view usage and cost broken down by tenant, department, user, and model | P1 |
| FR-O9 | Admins can inspect the full trajectory of any agent run within their tenant, including denied tool calls | P1 |

### 1.9 Administration

| ID | Requirement | Pri |
|---|---|---|
| FR-M1 | Admins manage departments and user grants | P0 |
| FR-M2 | Admins review and release quarantined documents | P0 |
| FR-M3 | Prompt templates are versioned; every answer records the version used | P0 |
| FR-M4 | The audit log is queryable and filterable, and is append-only | P0 |
| FR-M5 | Health endpoints: `/health/live` and `/health/ready` (dependency checks) | P0 |

### 1.10 Frontend

| ID | Requirement | Pri |
|---|---|---|
| FR-F1 | Chat with streaming answers and inline citation markers | P0 |
| FR-F2 | Citation panel opening the source at the cited page or timestamp | P0 |
| FR-F3 | Upload with drag-and-drop, progress, and live ingestion status | P0 |
| FR-F4 | Department switcher limited to granted departments | P0 |
| FR-F5 | Admin console for users, grants, documents, quarantine, and metrics | P1 |
| FR-F6 | Accessible to WCAG 2.1 AA; keyboard-navigable | P1 |
| FR-F7 | Tokens held in memory with silent refresh — never in `localStorage`; only theme preference and tenant brand hex are persisted | P0 |
| FR-F8 | A live agent trace panel shows reasoning steps and tool calls as they happen | P1 |
| FR-F9 | A clarifying question from the agent is rendered as a prompt the user can answer, resuming the run | P1 |
| FR-F10 | The UI conforms to [`docs/design-system.md`](docs/design-system.md) — tokens, Geist typography at 15px base, `h-14` topbar, `lg:w-60` sidebar, shadcn/ui variants | P0 |
| FR-F11 | Light and dark themes both supported, applied pre-paint from `localStorage` with no flash | P0 |
| FR-F12 | Per-tenant `--brand` override applies in light mode and is suppressed in dark, where brand is forced near-white for contrast | P1 |
| FR-F13 | All colour pairs meet WCAG 2.1 AA (4.5:1 text, 3:1 UI); the four corrections in `docs/design-system.md` §7 are applied, and a contrast audit runs in CI | P0 |
| FR-F14 | Fully responsive from 320px up; no horizontal page scroll; sidebar becomes a drawer below `lg`; touch targets ≥ 44px on coarse pointers | P0 |
| FR-F15 | Refusals rendered in `muted`, never as an error — a refusal is a correct outcome, not a malfunction | P0 |
| FR-F16 | No external font, style, or script origin, so the CSP stays `default-src 'self'` | P0 |

---

## 2. Non-functional requirements

### 2.1 Performance

| ID | Requirement |
|---|---|
| NFR-P1 | `/chat` p95 ≤ 3 s on the fast path, ≤ 12 s on the agent path, ≤ 500 ms cached |
| NFR-P1a | ≥ 60 % of production traffic is served by the fast path; agent-path invocation is justified by question complexity, not the default |
| NFR-P2 | `/search` p95 ≤ 800 ms |
| NFR-P3 | Retrieval alone p95 ≤ 300 ms; a single tool call p95 ≤ 500 ms |
| NFR-P4 | Ingestion ≤ 2 min for a 50-page PDF; ≤ 5 min per hour of audio |
| NFR-P5 | 100 concurrent chat sessions per environment without degradation |
| NFR-P6 | Cache hit ratio ≥ 30 % in steady state |

### 2.2 Availability and resilience

| ID | Requirement |
|---|---|
| NFR-R1 | 99.5 % monthly availability for the API |
| NFR-R2 | Multi-AZ for ECS, RDS, and ElastiCache in prod |
| NFR-R3 | Zero-downtime deployments via CodeDeploy blue/green |
| NFR-R4 | Automatic rollback on 5xx or latency alarm during deployment |
| NFR-R5 | Gateway calls retry with exponential backoff and jitter, behind a circuit breaker |
| NFR-R6 | A Qdrant outage degrades to an explicit error, never to an ungrounded answer |
| NFR-R6a | A failing tool returns a typed error the agent can reason about; it never silently returns empty results, which would look like "no evidence exists" |
| NFR-R6b | An in-flight agent conversation survives task replacement during blue/green cutover |
| NFR-R7 | RDS PITR with 7-day retention; S3 versioning enabled |
| NFR-R8 | RTO ≤ 4 h, RPO ≤ 1 h |

### 2.3 Security

Enumerated in [`SECURITY.md`](SECURITY.md). Summary of binding constraints: TLS 1.2+ everywhere; encryption at rest via KMS; no public database endpoints; least-privilege IAM; non-root containers; no secrets in images; ECR scanning on push; strict CORS allow-list; security headers on every response.

### 2.4 Quality

| ID | Requirement |
|---|---|
| NFR-Q1 | Backend line coverage ≥ 80 %; security, retrieval, and **tool** modules ≥ 90 % |
| NFR-Q2 | `ruff`, `mypy --strict`, `eslint`, `tsc` all clean |
| NFR-Q3 | Terraform passes `fmt`, `validate`, `tflint`, and `checkov` |
| NFR-Q4 | Every P0 requirement has at least one automated test referencing its ID |
| NFR-Q5 | Evaluation thresholds — faithfulness ≥ 0.90, citation correctness ≥ 0.95, refusal correctness ≥ 0.95, retrieval hit rate ≥ 0.85 |
| NFR-Q6 | CI blocks merge on any failing gate |
| NFR-Q7 | Trajectory thresholds — tool-selection accuracy ≥ 0.85, budget-exhaustion rate ≤ 0.05, and no run-over-run regression in trajectory efficiency (tool calls used versus necessary) |
| NFR-Q8 | Every tool has a direct unit test proving it denies a mismatched `TenantContext` |

### 2.5 Operability and cost

| ID | Requirement |
|---|---|
| NFR-C1 | All infrastructure is defined in Terraform; no console-created resources |
| NFR-C2 | Every project resource is tagged `Project=ekba`, `Environment`, `Owner`, `ManagedBy=terraform` |
| NFR-C3 | Dev and prod are fully isolated — separate state, VPCs, and accounts or account boundaries |
| NFR-C4 | Cost per answered query is measurable and reportable per tenant |
| NFR-C5 | Model routing demonstrably reduces cost versus always using the large model |
| NFR-C6 | Non-prod scales to zero outside working hours where practical |

---

## 3. Constraints and assumptions

**Constraints** — AWS only; Euri AI gateway is the sole model provider; Python 3.12+, Node 20+; developer workstations are Windows while CI and runtime are Linux, so committed tooling must be cross-platform.

**Verified, no longer assumptions** (live probe, 2026-08-15 — see [`docs/euri-gateway.md`](docs/euri-gateway.md)) — the gateway is OpenAI wire-compatible; **tool calling works**, including multi-turn tool results, forced `tool_choice`, and parallel calls, at every routing tier; streaming returns `usage`; embeddings support batching and `dimensions` truncation. The agent architecture is buildable as specified.

**Superseded by verification** — the brief's `gemini-embedding-2-preview` returns 403 on this account (premium, wallet-gated) and `gemini-embedding-001` reports flat token usage. The embedding model of record is **`text-embedding-3-small` at 1536 dimensions**.

**Remaining assumptions** — Cognito is the sole identity provider for v1; tenants are provisioned by an operator rather than self-service; a document corpus in the low millions of chunks per tenant; gateway wallet credits remain funded for `premium` models, with the non-premium fallback chain covering the gap when they do not.

**Explicitly out of scope** — EKS, Bedrock, Pinecone, Supabase, **write-capable tools**, **outbound messaging tools**, **arbitrary web fetch**, cross-tenant federated search, model fine-tuning, on-prem deployment, self-service tenant signup.

The excluded tool classes are a deliberate security position, not an oversight. Each would convert a successful prompt injection from a wrong answer into an unauthorised action. They can be revisited once the guardrails have production evidence behind them, and each would need its own threat review.
