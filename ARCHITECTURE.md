# Architecture — Enterprise Knowledge-Base Automation (EKBA)

**Version:** 2.0 · **Date:** 2026-08-15 · **Status:** Approved for implementation
**Change from 1.0:** the query path is now a **tool-calling agent** built on LangGraph, not a fixed pipeline. See §5 and §6.

---

## 1. Design principles

1. **Authorisation is a retrieval concern.** Access control is applied inside every tool, derived from server-side context — never from a prompt and never from an argument the model supplied. A chunk the caller cannot read is never retrieved, so it can never leak.
2. **The agent decides; the platform constrains.** The agent chooses *what to investigate and which tools to call*. It never chooses *what it is allowed to see*, how many calls it may make, or whether its answer ships. Autonomy over strategy, zero autonomy over safety.
3. **Grounded or silent.** Every claim traces to a retrieved chunk. When evidence is insufficient, the system refuses rather than guessing.
4. **Citations are verified, never trusted.** The model proposes citations; the server validates them against chunks actually supplied.
5. **Every loop is bounded.** Tool calls, iterations, tokens, and wall-clock time all have hard caps. An unbounded agent is an unbounded bill.
6. **Everything is metered and traced.** One correlation ID binds the HTTP response, logs, every tool call, and the LangSmith trace.
7. **Modality is an ingestion problem.** Audio, video, and images are normalised to text at ingest so the query path sees one representation — with tools available to go back to the original when the text isn't enough.
8. **Stateless compute.** ECS tasks hold no session state. Agent state lives in a Postgres checkpointer, so any task can resume any conversation and blue/green cutover is safe.

---

## 2. System context

```mermaid
graph TB
    subgraph Users
        EU[Employee]
        AD[Department Admin]
        SA[Tenant Admin]
    end

    subgraph Edge
        CF[CloudFront + WAF]
        ALB[Application Load Balancer]
    end

    subgraph "Private VPC"
        API[ECS Fargate · FastAPI]
        AG[LangGraph Agent Runtime<br/>supervisor + specialists + tools]
        WRK[ECS Fargate · Ingestion Workers]
        PG[(RDS PostgreSQL<br/>+ agent checkpointer)]
        RD[(ElastiCache Redis)]
        QD[(Qdrant)]
    end

    subgraph "AWS Managed"
        COG[Cognito User Pool]
        S3[(S3 · raw documents)]
        SM[Secrets Manager]
        SQS[SQS ingestion queue]
        TR[Amazon Transcribe]
        CW[CloudWatch]
    end

    subgraph External
        EURI[Euri AI Gateway<br/>Gemini embed · OpenAI generate]
        LS[LangSmith]
    end

    EU & AD & SA --> CF --> ALB --> API
    EU & AD & SA -.JWT.-> COG
    API --> AG
    AG --> PG & RD & QD & S3
    API --> PG & SM
    AG --> EURI & LS
    API --> CW
    SQS --> WRK --> S3 & PG & QD & TR & EURI
```

### Actors and roles

| Role | Cognito group | Capabilities |
|---|---|---|
| `user` | `ekba-user` | Query and search within granted departments; upload to granted departments; view and delete own documents; give feedback |
| `dept_admin` | `ekba-dept-admin` | All `user` rights, plus manage documents and grants within owned departments |
| `admin` | `ekba-admin` | Tenant-wide: manage departments, users, grants, prompt releases; view operational metrics, agent trajectories, usage, and audit log |

Roles are carried as Cognito groups in the JWT `cognito:groups` claim. `tenant_id` and `department_ids` are re-resolved server-side from the database on every request — **the JWT authenticates, but its authorisation claims are never trusted alone.**

---

## 3. Component responsibilities

| Component | Responsibility |
|---|---|
| **React SPA** | Auth (Cognito PKCE), chat with streaming, **live agent reasoning trace**, citation viewer with S3 presigned deep links, upload, admin console |
| **API service** | HTTP surface, authn/authz, validation, input guardrails, agent invocation, metering |
| **Agent runtime** | LangGraph supervisor, specialist sub-agents, tool dispatch, budget enforcement, verification loop |
| **Tool layer** | The agent's only route to data. Each tool independently enforces tenant and department authorisation |
| **Ingestion workers** | Consume SQS, parse and normalise files, scan for embedded injection, chunk, embed, upsert to Qdrant |
| **Qdrant** | Vector store; payload filtering by `tenant_id` and `department_id`; HNSW index |
| **PostgreSQL** | System of record, plus the LangGraph checkpointer for durable agent state |
| **Redis** | Semantic answer cache, rate-limit counters, budget counters, idempotency keys |
| **S3** | Immutable raw documents and derived artefacts, versioned, SSE-KMS |
| **LangSmith** | Agent traces including every tool call, prompt versioning, trajectory evaluation |
| **CloudWatch** | Structured logs, metrics, alarms, dashboards |

---

## 4. Ingestion pipeline

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant API
    participant S3
    participant SQS
    participant W as Worker
    participant AI as Euri Gateway
    participant Q as Qdrant
    participant PG as Postgres

    U->>API: POST /documents/upload
    API->>API: authz · filename sanitise · MIME sniff · size cap
    API->>S3: put raw object (tenant/dept prefix)
    API->>PG: insert document + ingestion_job (pending)
    API->>SQS: enqueue job
    API-->>U: 202 { document_id, job_id }

    W->>SQS: receive
    W->>S3: fetch raw
    W->>W: malware + type verification
    W->>W: parse → normalise to text (per modality)
    W->>W: indirect prompt-injection scan
    W->>W: chunk + attach metadata
    W->>AI: embed batches
    W->>Q: upsert vectors (tenant + dept payload)
    W->>PG: job = completed, checksum, version, chunk count
```

### 4.1 Normalisation by modality

Everything becomes text before embedding — the embedding endpoint accepts text, not raw media. The **original is always preserved**, because the agent has tools to go back to it (§6.3) when the normalised text proves insufficient.

Embedding model of record: **`text-embedding-3-small`, 1536 dimensions**, called in batches (verified: list input returns vectors in request order). The brief's `gemini-embedding-2-preview` is unavailable on this gateway account and `gemini-embedding-001` cannot be metered — see [`docs/euri-gateway.md`](docs/euri-gateway.md) §3.

| Input | Normalisation | Citation locator |
|---|---|---|
| PDF (digital) | Text extraction; tables → Markdown; embedded figures → image path | `page_number` |
| PDF (scanned) | OCR per page, then as above | `page_number` |
| DOCX / PPTX / TXT / MD / HTML | Structural text extraction; HTML sanitised | `section` |
| XLSX / CSV | Sheet → Markdown table; large sheets split on row boundaries with headers repeated | `sheet`, `row_range` |
| Image | Vision-model caption + OCR | `source_uri` |
| Audio | Amazon Transcribe → timestamped transcript | `timestamp_start_ms` |
| Video | Audio transcript + keyframe captions, interleaved by timestamp | `timestamp_start_ms` |

**Tables are never split mid-table** when they fit a chunk; when they must split, the header row repeats in every fragment.

### 4.2 Chunking

Recursive, structure-aware: split on headings, then paragraphs, then sentences. Target **800 tokens**, overlap **120 tokens**. Chunks below 50 tokens merge into their neighbour. Full rules in `.claude/rules/data.md`.

### 4.3 Vector payload

| Field | Purpose |
|---|---|
| `document_id`, `chunk_id` | Identity and citation resolution |
| `document_name` | Human-readable citation label |
| `page_number` | Deep-link target |
| `source_uri` | S3 URI of the original file |
| `owner_id` | Uploader; required for delete authorisation |
| `tenant_id` | **Mandatory filter — hard isolation boundary** |
| `department_id` | **Mandatory filter — RBAC boundary** |
| `document_version`, `checksum` | Versioning, dedupe, cache invalidation |
| `created_at` | Recency ranking and retention |
| `modality`, `language`, `timestamp_start_ms`, `heading_path`, `trust_score` | Multimodal citation, filtering, poisoning defence |

---

## 5. The agent

The query path is an **autonomous tool-calling agent**. It receives a question and decides for itself what to investigate, which tools to call, whether the evidence it has gathered is sufficient, and whether to answer, ask for clarification, or refuse.

### 5.1 Why an agent rather than a pipeline

A fixed pipeline does one retrieval and hopes it was the right one. Real enterprise questions don't cooperate:

- *"What's our parental leave policy and how does it differ from last year's?"* — two retrievals against two document versions, then a comparison.
- *"In the Q3 architecture review recording, what did they decide about the payment retry logic?"* — locate the recording, find the relevant window in a two-hour transcript, read around it.
- *"Does the vendor contract let us terminate early, and what's the penalty?"* — find the clause, then find the schedule the clause references, which is a table in a different section.
- *"What's the total travel budget across Sales and Marketing?"* — two department scopes, a table in each, then arithmetic the model must not do in its head.

Each needs a different number of steps, decided after seeing intermediate results. That decision is what makes this agentic — and it is genuinely non-trivial, which is why every part of it is bounded and observed.

### 5.2 Topology — supervisor with specialists and a critic

```mermaid
graph TD
    IN[POST /chat] --> AUTH[JWT auth · TenantContext built server-side]
    AUTH --> GI[Input guardrail · injection scan]
    GI --> CACHE{Semantic cache hit?}
    CACHE -->|yes| RESP[Response]
    CACHE -->|no| TRIAGE[Triage]

    TRIAGE -->|simple lookup| FAST[Fast path · single retrieval]
    TRIAGE -->|complex| SUP[Supervisor]
    FAST --> SYN

    SUP -->|delegate| RES[Researcher]
    SUP -->|delegate| MED[Media analyst]
    SUP -->|delegate| TAB[Table analyst]
    SUP -->|ambiguous| CLR[Ask clarifying question] --> RESP

    RES & MED & TAB --> TOOLS[ToolNode<br/>authorised tool execution]
    TOOLS --> OBS[Observe · update evidence]
    OBS --> BUD{Budget remaining?}
    BUD -->|yes| SUP
    BUD -->|exhausted| REF[Refuse]

    SUP -->|evidence sufficient| SYN[Synthesise + cite]
    SYN --> VER[Verifier · critic]
    VER -->|grounded| GO[Output guardrail]
    VER -->|gaps, budget left| SUP
    VER -->|gaps, no budget| REF
    GO --> METER[Meter + trace] --> RESP
    REF --> METER
```

### 5.3 Nodes

| Node | Type | Responsibility |
|---|---|---|
| `triage` | Router | Classifies complexity and language. Simple factual lookups take a single-retrieval **fast path** — most traffic never invokes the full agent, which keeps p95 latency and cost sane. |
| `supervisor` | Planner | Builds and revises the plan. Decides which specialist to delegate to next, or that evidence is sufficient, or that the question is ambiguous and needs clarification. |
| `researcher` | Specialist | Iterative knowledge-base investigation — searches, reads around promising hits, follows cross-references between documents. |
| `media_analyst` | Specialist | Figures, diagrams, and recordings — inspects images, reads transcript windows. |
| `table_analyst` | Specialist | Structured and numeric questions — queries extracted tables, performs arithmetic via a tool rather than in-model. |
| `tool_node` | Executor | LangGraph `ToolNode`. Executes tool calls, enforces authorisation and budget, returns typed results. |
| `synthesise` | Generator | Composes the answer from gathered evidence, with citations. |
| `verifier` | Critic | Checks grounding and citation validity. Can send the supervisor back for more evidence — **the loop that most improves answer quality.** |
| `clarify` | Interrupt | Uses LangGraph `interrupt()` to ask the user a question and end the turn. |
| `refuse` | Terminal | Emits the canonical refusal string. |

### 5.4 State

```python
class AgentState(TypedDict):
    # immutable, server-injected — the agent can read it, never write it
    ctx: TenantContext          # tenant_id, user_id, role, granted_department_ids
    correlation_id: str

    question: str
    language: str
    plan: list[PlanStep]
    messages: Annotated[list[AnyMessage], add_messages]

    evidence: list[EvidenceChunk]     # everything retrieved, deduplicated
    tool_calls: list[ToolCallRecord]  # full audit trail of the trajectory

    budget: Budget                    # remaining calls, iterations, tokens, seconds
    draft_answer: str | None
    citations: list[Citation]
    verdict: Literal["pending", "grounded", "insufficient", "ambiguous"]
```

`ctx` is placed in state by the API layer after JWT verification and is **never derived from model output**. This is the single most important line in the agent design: it is what makes tool-call hijacking (§ `SECURITY.md` T-AG1) a non-event rather than a breach.

### 5.5 Budgets — hard caps

| Budget | Default | On exhaustion |
|---|---|---|
| Tool calls per request | 12 | Refuse with what's gathered |
| Supervisor iterations | 6 | Refuse |
| Verification retries | 2 | Refuse |
| Wall clock | 45 s | Refuse |
| Context tokens | 24 000 | Drop lowest-scoring evidence |
| Output tokens | 1 500 | Truncate |
| LangGraph `recursion_limit` | 30 | Backstop — should never be reached |

Budgets are enforced in the graph, not requested in a prompt. A prompt that says "use at most 12 tools" is a suggestion; a counter that raises at 13 is a control.

### 5.6 Model routing

Verified model IDs and live prices (USD per million tokens, from `GET /models`, 2026-08-15). **Tool calling was confirmed working at every tier**, including `gpt-4.1-nano` — which is what makes cheap models usable inside the graph.

| Node | Model | In | Out |
|---|---|---|---|
| `triage` | `gpt-4.1-nano` | 0.10 | 0.40 |
| `verifier` | `gpt-4.1-nano` | 0.10 | 0.40 |
| Fast-path answer | `gpt-4.1-mini` | 0.40 | 1.60 |
| Specialist tool loops | `gpt-4.1-mini` | 0.40 | 1.60 |
| `supervisor` | `gpt-4.1` | 2.00 | 8.00 |
| `synthesise` | `gpt-4.1` | 2.00 | 8.00 |
| Injection classifier | `llama-guard-4-12b` | 0.20 | 0.20 |

Indicative cost per answered query: **~$0.005 fast path, ~$0.02 agent path** — a ~4× spread. The NFR-P1a fast-path target (≥ 60 % of traffic) is therefore a cost control as much as a latency one.

**Fallback.** `gpt-4.1` is a `premium` model; a 403 means the gateway wallet is empty and every request using it is failing. The client fails over to the non-premium chain (`gpt-4.1-mini` → `llama-3.3-70b-versatile` → `openai/gpt-oss-20b`), sets `fallback_used`, and alarms. Routing and fallback are recorded per call in `request_usage`, so the cost of agency is measurable rather than assumed.

Full integration reference: [`docs/euri-gateway.md`](docs/euri-gateway.md).

### 5.7 Durability and streaming

A **Postgres checkpointer** persists state after every node, so a conversation survives task replacement (essential during blue/green) and a clarification interrupt can be resumed hours later.

The SPA streams via `astream_events`: reasoning steps and tool calls appear live — *"searching HR policies…", "reading Leave Policy.pdf p.4…"* — then answer tokens, then a terminal `done` event with usage. Showing the trajectory is a trust feature: an agent that visibly consulted three documents is far easier to believe than one that produced a paragraph from nowhere.

### 5.8 Semantic cache

Key = SHA-256 over: normalised question · `tenant_id` · **sorted granted `department_ids`** · knowledge-base version · prompt version · model · temperature and top-p.

Including the department set is essential — two users with different grants must never share an entry, or the cache silently becomes an access-control bypass. Only *verified, grounded* answers are cached; refusals and clarifications are not. TTL 24 h, near-miss similarity threshold 0.97.

### 5.9 `/chat` response contract

```jsonc
{
  "answer": "string",
  "citations": [{ "document_id": "…", "chunk_id": "…", "document_name": "…",
                  "page_number": 12, "source_uri": "s3://…", "score": 0.87 }],
  "retrieved_chunks": [{ "chunk_id": "…", "score": 0.87, "used": true }],
  "agent_trajectory": [{ "step": 1, "node": "researcher", "tool": "search_knowledge_base",
                         "arguments_summary": "parental leave eligibility",
                         "result_summary": "4 chunks from Leave Policy.pdf",
                         "latency_ms": 180 }],
  "tool_calls_made": 4, "iterations": 2,
  "model_used": "…", "input_tokens": 0, "output_tokens": 0,
  "estimated_cost": 0.0, "latency_ms": 0, "cache_hit": false,
  "trace_id": "…", "confidence": 0.0
}
```

`agent_trajectory` carries **summaries, never raw tool output** — raw output can contain content the caller is not entitled to see in full, and it is attacker-influenced text.

`confidence` is derived from retrieval scores, evidence agreement, citation coverage, and verifier verdict — never self-reported by the model. Models are fluent but systematically miscalibrated about their own certainty.

---

## 6. Tool catalogue

Tools are the agent's **only** route to data. There is no direct database, Qdrant, or S3 access from any agent node.

Every tool, without exception:

- Receives `TenantContext` **injected by the runtime**, never as a model-supplied argument
- Enforces tenant and department authorisation itself, independently
- Validates arguments against a Pydantic schema
- Is **read-only** in v1
- Is rate-limited, budget-counted, audited, and traced
- Returns typed, delimited results treated as untrusted data

### 6.1 Retrieval

| Tool | Arguments | Purpose |
|---|---|---|
| `search_knowledge_base` | `query`, `department?`, `modality?`, `top_k≤20` | Hybrid dense + sparse semantic search. The workhorse. |
| `keyword_search` | `terms[]`, `department?`, `top_k≤20` | Exact-match lookup for policy numbers, codes, and identifiers that semantic search blurs. |
| `expand_chunk` | `chunk_id`, `before≤3`, `after≤3` | Read the neighbouring chunks. Lets the agent recover context a chunk boundary cut off. |
| `fetch_document_page` | `document_id`, `page_number` | Full text of one page, for when a chunk is clearly mid-argument. |
| `list_documents` | `department?`, `name_contains?`, `updated_after?` | Discover what exists in scope — how the agent answers "which policy covers this?" |
| `get_document_metadata` | `document_id` | Version, owner, dates, status. Used for "is this current?" and version comparisons. |

### 6.2 Multimodal

| Tool | Arguments | Purpose |
|---|---|---|
| `read_transcript_window` | `document_id`, `start_ms`, `end_ms≤600 000` | Timestamped transcript slice — locate a decision inside a long recording. |
| `inspect_figure` | `document_id`, `page_number`, `question` | Vision model against a specific diagram or chart, asking a targeted question. The ingest-time caption is a summary; this is a close reading. |

### 6.3 Analysis

| Tool | Arguments | Purpose |
|---|---|---|
| `query_table` | `document_id`, `table_id`, `question` | Structured query over an extracted table. Reading a Markdown table in-context is where quiet numeric errors come from. |
| `calculate` | `expression` | Sandboxed arithmetic — no `eval`, no names, no attribute access. LLMs do arithmetic badly and confidently, which is the worst combination for a finance query. |

### 6.4 Context and control

| Tool | Arguments | Purpose |
|---|---|---|
| `resolve_glossary` | `term` | Expand tenant-specific acronyms and jargon. Enterprise corpora are dense with them, and a wrong expansion silently derails retrieval. |
| `list_accessible_departments` | — | Scope introspection, so the agent can say *"that's in Legal, which you don't have access to"* instead of an opaque refusal. Returns only the caller's own grants. |
| `ask_clarifying_question` | `question` | Ends the turn and asks the user. Better one question than a confident answer to the wrong interpretation. |

### 6.5 Availability by role

| Tool group | `user` | `dept_admin` | `admin` |
|---|:---:|:---:|:---:|
| Retrieval · multimodal · analysis · context | ✅ scoped to grants | ✅ scoped to grants | ✅ scoped to tenant |
| `list_accessible_departments` | own grants | own + managed | tenant-wide |

Widening the catalogue by role is a **capability** change; it never widens the *data* boundary, which stays defined by the grant table.

### 6.6 Deliberately excluded from v1

No write tools, no document mutation, no email or messaging, no arbitrary HTTP fetch, no code execution beyond sandboxed arithmetic, no cross-tenant tools of any kind.

Every one of these turns a successful prompt injection from *"the agent said something wrong"* into *"the agent did something wrong, to someone else's data."* Read-only is the correct default until the guardrails have production evidence behind them. Write capability, if added later, requires human confirmation per action and its own threat review.

---

## 7. Data model

```mermaid
erDiagram
    tenants ||--o{ users : has
    tenants ||--o{ departments : has
    tenants ||--o{ documents : owns
    departments ||--o{ documents : contains
    departments ||--o{ user_departments : grants
    users ||--o{ user_departments : holds
    users ||--o{ conversations : starts
    conversations ||--o{ messages : contains
    conversations ||--o{ agent_checkpoints : persists
    messages ||--o{ agent_runs : produces
    agent_runs ||--o{ tool_invocations : records
    documents ||--o{ ingestion_jobs : triggers
    messages ||--o{ user_feedback : receives
    messages ||--o{ request_usage : meters
    tenants ||--o{ audit_events : records
    prompt_releases ||--o{ messages : versions
```

| Table | Notes |
|---|---|
| `tenants` | Organisation; root isolation boundary |
| `departments` | HR, Finance, Legal…; the RBAC unit |
| `users` | Mirrors Cognito `sub`; role, tenant, status |
| `user_departments` | Grant table (user × department × permission) |
| `documents` | Metadata, S3 URI, version, checksum, owner, status |
| `ingestion_jobs` | State machine, retry count, error detail |
| `conversations` / `messages` | Chat history with per-message citations |
| **`agent_runs`** | One row per agent invocation — plan, iterations, tool-call count, verdict, budget consumption |
| **`tool_invocations`** | One row per tool call — tool, validated arguments, result summary, latency, authorisation outcome. **The agent's audit trail.** |
| **`agent_checkpoints`** | LangGraph durable state for resumable conversations |
| `request_usage` | One row per model call — the cost and performance ledger |
| `user_feedback` | Thumbs and free text, joined to LangSmith |
| `prompt_releases` | Versioned prompt templates per node; every answer records which it used |
| `audit_events` | Append-only security log — never updated, never deleted |

All tenant-scoped tables carry `tenant_id` with a composite index leading on it. Postgres RLS is enabled as defence in depth behind application-level filtering.

`tool_invocations` is what makes an agent debuggable in production. When someone disputes an answer six months from now, the question is not "what did the model say" but "what did it look at, and was it allowed to."

---

## 8. Deployment topology

```mermaid
graph TB
    subgraph "VPC 10.0.0.0/16"
        subgraph "Public subnets"
            ALB[ALB<br/>prod + test listener]
            NAT[NAT Gateway]
        end
        subgraph "Private app subnets"
            B[Blue task set]
            G[Green task set]
            W[Ingestion workers]
            QD[Qdrant service]
        end
        subgraph "Private data subnets"
            PG[(RDS Multi-AZ)]
            RD[(ElastiCache)]
        end
    end
    CF[CloudFront + WAF] --> ALB
    ALB --> B & G
    B & G --> PG & RD & QD
    CD[CodeDeploy] -. shifts traffic .-> ALB
```

**Blue/green.** ECS uses the `CODE_DEPLOY` controller. CodeDeploy stands up a green task set, exposes it on the ALB test listener, runs validation hooks, then shifts production traffic. Alarms on 5xx rate and p95 latency are auto-rollback triggers.

The Postgres checkpointer matters here: an agent conversation mid-clarification survives the cutover, because its state was never in the task's memory.

**Network isolation.** RDS and ElastiCache sit in data subnets with no route to an internet gateway and no public endpoint. Egress to the Euri gateway leaves through the NAT gateway. S3, Secrets Manager, ECR, and CloudWatch are reached over VPC endpoints.

---

## 9. Observability

**Correlation.** Every request gets a UUID at the edge, echoed in `X-Correlation-ID`, attached to every log line **and every tool invocation**, propagated into the LangSmith trace, and stored on `agent_runs`, `request_usage`, and `audit_events`.

**Agent-specific metrics** — tool calls per request (p50/p95), iterations per request, budget-exhaustion rate, verifier rejection rate, clarification rate, fast-path vs agent-path ratio, per-tool latency and error rate, per-tool authorisation-denial count.

Watch **budget-exhaustion rate** and **verifier rejection rate** closely. Rising exhaustion means the agent is thrashing — usually a retrieval quality problem wearing an agent costume. Rising rejection means synthesis is drifting from its evidence.

**Standard metrics** — request count, 4xx, 5xx, p50/p95 latency, task CPU and memory, cache hit ratio, failed ingestion jobs, model failures, Qdrant failures, auth failures, token spend per tenant.

**Alarms** — unhealthy ECS targets, 5xx rate, p95 latency regression, deployment failure, RDS connection saturation, ingestion DLQ depth, anomalous per-tenant token spend, **agent budget-exhaustion spike**, **tool authorisation-denial spike** (a strong injection-attempt signal).

**LangSmith** — full agent traces with every node transition and tool call, prompt versions per node, retrieved document IDs, routing decisions, latency, tokens, user feedback, and scheduled trajectory evaluations.

---

## 10. Evaluation

`evals/dataset.jsonl` records carry `{question, expected_answer, expected_document, expected_keywords, expected_tools?, max_expected_tool_calls?}` and include deliberately **unanswerable** and **ambiguous** cases.

Scored on: retrieval precision, hit rate, answer relevance, faithfulness, citation correctness, refusal correctness, latency, tokens, cost — plus **agent-specific** measures: tool-selection accuracy, trajectory efficiency (calls used versus necessary), budget-exhaustion rate, and clarification appropriateness.

Trajectory efficiency is the metric that keeps agency honest. An agent that reaches the right answer in nine tool calls where two would do is not clever — it is expensive, slow, and about to become a cost incident at scale.

Thresholds gate promotion to production.

---

## 11. Deferred (explicitly out of scope for v1)

EKS · Bedrock · Pinecone · Supabase · **write-capable tools** · **outbound messaging tools** · **arbitrary web fetch** · cross-tenant federated search · fine-tuning · on-prem deployment · SSO beyond Cognito federation.
