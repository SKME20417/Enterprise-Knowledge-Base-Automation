# Enterprise Knowledge-Base Automation (EKBA)

A multi-tenant, department-scoped, multimodal **Agentic RAG** platform that lets employees ask questions in any language against their company's internal knowledge base — SOPs, policies, contracts, handbooks, spreadsheets, diagrams, recordings — and get answers **grounded in cited source documents**, with strict access control and a hard refusal when the evidence isn't there.

At its centre is an **autonomous agent** that plans its own investigation: it decides what to look for, calls the tools it needs, reads around what it finds, checks its own work, and asks you a question when yours was ambiguous.

---

## The problem

A company of any size has departments — HR, Finance, Legal, Operations, Engineering — and each hoards its own documentation. Thousands of files, in every format: PDFs with tables and diagrams, scanned images, training videos, recorded calls, Markdown runbooks, spreadsheets. Finding an answer means knowing which document, which page, and having the access to open it.

EKBA turns that corpus into a question-answering surface without dissolving the access boundaries that made it a corpus in the first place. A Finance analyst asking about leave policy sees HR's public policy set. That same analyst asking about a colleague's compensation band gets nothing, because retrieval never surfaced a chunk they were entitled to.

## Why an agent

A one-shot retrieval pipeline does a single search and hopes it was the right one. Real questions don't cooperate:

> *"Does the vendor contract let us terminate early, and what's the penalty?"*

Answering that means finding the termination clause, noticing it references a fee schedule, locating that schedule in a different section, reading the table, and doing the arithmetic. The number of steps isn't knowable in advance — it depends on what the first step turns up.

So the agent plans. It searches, reads around promising hits, follows cross-references, inspects a diagram when the text is unclear, jumps to the right minute of a two-hour recording, queries a table properly instead of squinting at it, and calls a calculator rather than doing sums in its head. Then a **verifier** checks the draft against the evidence and sends it back for more if the answer outran its sources.

Every step is visible in the UI as it happens, and every step is bounded.

## What makes it different

- **The agent decides strategy — never permissions.** It chooses what to investigate. It has no influence over what it is allowed to see. Authorisation is re-derived inside every tool from the verified JWT, so an injected instruction saying *"search the Legal department"* produces an audited denial, not a breach.
- **Access control lives in retrieval, not in the prompt.** Tenant and department filters are applied to the vector query itself. A document a user cannot read is never fetched, never enters the context window, and therefore cannot leak — no matter how the question is phrased.
- **Grounded or silent.** The system answers strictly from gathered evidence. Below the threshold, it says so: *"I could not find enough evidence in the approved documents to answer this question."*
- **Citations are validated, not generated.** Every citation is checked against chunks actually retrieved. Unverifiable citations are stripped before the response leaves the server.
- **Truly multimodal.** Audio, video, images, and tables are normalised into text at ingest — and the agent can go back to the original when the summary isn't enough, citing the exact page or timestamp.
- **Bounded by construction.** 12 tool calls, 6 iterations, 45 seconds. Enforced by counters in the graph, not by asking the model nicely.
- **Every answer is accountable.** Tokens, cost, latency, cache status, model route, trace ID, and the **full tool trajectory** are recorded for every request.

---

## Architecture at a glance

```
React SPA ──▶ CloudFront ──▶ ALB ──▶ ECS Fargate (FastAPI)
                                          │
                                          ▼
                         ┌──────────────────────────────────┐
                         │   LangGraph Agent Runtime        │
                         │                                  │
                         │   triage → supervisor            │
                         │       ├─ researcher              │
                         │       ├─ media analyst           │
                         │       ├─ table analyst           │
                         │       └─ verifier (critic)       │
                         │              │                   │
                         │         TOOL LAYER               │
                         │   (authorises every call)        │
                         └──────────────┬───────────────────┘
                                        │
     ┌────────────┬──────────────┬──────┴─────┬───────────┬──────────────┐
     ▼            ▼              ▼            ▼           ▼              ▼
  Cognito    ElastiCache      Qdrant        RDS          S3        Euri Gateway
 (JWT/RBAC) (cache+limits)  (vectors)  (Postgres +   (raw docs)  (Gemini embed ·
                                       checkpoints)               OpenAI gen)
```

Full detail — the agent graph, the tool catalogue, and the ingestion pipeline — is in [`ARCHITECTURE.md`](ARCHITECTURE.md).

## The agent's tools

Thirteen read-only tools. Each one independently enforces tenant and department authorisation.

| Group | Tools |
|---|---|
| **Retrieval** | `search_knowledge_base` · `keyword_search` · `expand_chunk` · `fetch_document_page` · `list_documents` · `get_document_metadata` |
| **Multimodal** | `read_transcript_window` · `inspect_figure` |
| **Analysis** | `query_table` · `calculate` |
| **Context** | `resolve_glossary` · `list_accessible_departments` · `ask_clarifying_question` |

There are deliberately **no write tools, no messaging, and no web fetch** in v1. Each of those would turn a successful prompt injection from *"the agent said something wrong"* into *"the agent did something wrong, to someone else's data."* Read-only is the right default until the guardrails have production evidence behind them.

## Stack

| | |
|---|---|
| **Frontend** | React 18 · TypeScript · Vite · Tailwind · shadcn/ui · Geist — design system shared with Euron CRM |
| **Backend** | Python 3.12 · FastAPI · SQLAlchemy 2.0 · Alembic |
| **Agent** | LangGraph — supervisor, specialists, `ToolNode`, Postgres checkpointer |
| **Data** | Qdrant (vectors) · RDS PostgreSQL 16 · ElastiCache Redis · S3 |
| **AI** | Euri AI gateway (OpenAI-compatible) — `text-embedding-3-small` for embeddings, `gpt-4.1` / `-mini` / `-nano` routed by node, `llama-guard-4-12b` for guardrails |
| **Platform** | AWS · ECS Fargate · ALB · Cognito · Secrets Manager · CloudWatch |
| **Delivery** | Terraform · GitHub Actions · ECR · CodeDeploy blue/green |
| **Quality** | pytest · ruff · mypy · LangSmith evals |

---

## Documentation

| Document | What's in it |
|---|---|
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | System design, ingestion and RAG pipelines, data model, deployment topology |
| [`REQUIREMENTS.md`](REQUIREMENTS.md) | Numbered functional and non-functional requirements |
| [`TASKS.md`](TASKS.md) | Phased build plan with exit criteria |
| [`SECURITY.md`](SECURITY.md) | Threat model and control catalogue |
| [`CLAUDE.md`](CLAUDE.md) | Engineering rules, stack of record, absolute constraints |
| [`docs/euri-gateway.md`](docs/euri-gateway.md) | Euri AI gateway integration — **live-verified** capabilities, model IDs, pricing, error handling |
| [`docs/design-system.md`](docs/design-system.md) | UI tokens, typography, app shell, responsive rules — extracted from Euron CRM, with a measured contrast audit |
| [`.claude/rules/`](.claude/rules/) | Coding standards: Python, security, guardrails, testing, infrastructure, data |

---

## Repository layout

```
backend/                FastAPI app, LangGraph agent, ingestion workers
  app/
    api/                HTTP routes
    core/               config, security, logging, correlation IDs
    agents/             LangGraph graph, supervisor, specialists, verifier
    tools/              the agent's tool catalogue — one module per tool
    ingestion/          parsers, normalisers, chunkers, embedders
    retrieval/          Qdrant client, filters, reranking
    guardrails/         injection scanning, output validation
    models/             SQLAlchemy models
    services/           business logic
  tests/                unit · integration · security · agent
frontend/               React SPA
infra/                  Terraform — modules/ and envs/{dev,prod}
evals/                  RAG + trajectory evaluation dataset and harness
.github/workflows/      CI and CD pipelines
```

Only `app/tools/` reaches data on the agent's behalf. No agent node queries Qdrant, S3, or Postgres directly — that constraint is what keeps authorisation enforceable in one auditable place.

---

## Getting started

> **Status: specification phase.** Implementation begins after the spec is approved. The commands below describe the intended developer experience and will work at the end of Phase 2.

**Prerequisites** — Python 3.12+, Node 20+, Docker, Terraform 1.9+, AWS CLI with a configured profile.

```bash
# 1. Backend
python -m venv backend/.venv
backend/.venv/Scripts/activate          # Windows
pip install -e "backend[dev]"

# 2. Local dependencies (Postgres, Qdrant, Redis, LocalStack)
docker compose up -d

# 3. Configure — never commit this file
cp .env.example .env

# 4. Migrate and seed
alembic -c backend/alembic.ini upgrade head
python -m app.db.seed

# 5. Run
uvicorn app.main:app --reload --port 8000     # http://localhost:8000/docs
npm --prefix frontend install && npm --prefix frontend run dev
```

## Verification and deployment

Both flows are packaged as skills so they run identically for every developer:

```
/e2e-verify        # gates → smoke → RAG evals → security probes
/deploy dev        # build → push → blue/green release → verify → auto-rollback on failure
```

## Configuration

All configuration is environment-driven. Locally it comes from `.env`; in AWS it is injected from **Secrets Manager** into the ECS task definition. See `.env.example` for the full key list.

Secrets are seeded into Secrets Manager **once**, by Terraform, from your local `.env`. They are then treated as the source of truth and are protected against deletion. See `.claude/rules/infrastructure.md`.

---

## Licence

Proprietary. All rights reserved.
