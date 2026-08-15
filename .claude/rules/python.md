# Rules — Python

Applies to everything under `backend/`. Read before editing Python.

---

## 1. Language and tooling

- **Python 3.12+.** Use `datetime.UTC`, `StrEnum`, PEP 604 unions (`X | None`), and the generics syntax freely.
- `ruff` for lint and format. `mypy --strict` for types. `pytest` for tests. No other formatters.
- Line length 100. Double quotes. Sorted imports (ruff's isort rules).
- Dependencies pinned in `pyproject.toml`. Add a dependency only when it earns its place — every one is a supply-chain liability.

## 2. Types

- **Every function has annotated parameters and a return type.** No implicit `Any`.
- No bare `Any` without a comment justifying it. Prefer `object` when you truly accept anything.
- Pydantic v2 models for all I/O boundaries — HTTP bodies, gateway responses, queue messages.
- Domain types over primitives where confusion is possible: `TenantId = NewType("TenantId", UUID)`. Passing a `user_id` where a `tenant_id` belongs should be a type error, not a security incident.
- `TypedDict` or dataclasses for internal structures; dicts of unknown shape are banned in business logic.

## 3. Async

- **The entire request path is async.** `async def` routes, async SQLAlchemy, `httpx.AsyncClient`, `redis.asyncio`.
- **Never call blocking I/O inside a coroutine.** One blocking call stalls the whole event loop and every concurrent request with it. If a library is sync-only, wrap it: `await asyncio.to_thread(fn, ...)`.
- Reuse clients — one `AsyncClient` and one connection pool per process, created at startup, closed at shutdown via the lifespan handler. Creating a client per request is a resource leak wearing a disguise.
- Bound concurrency with a semaphore when fanning out (embedding batches, parallel retrieval).
- Every external call gets an explicit timeout. No exceptions.

## 4. Project structure

```
app/
  api/v1/           routers — HTTP only
  core/             config, security, logging, correlation, exceptions
  models/           SQLAlchemy ORM
  schemas/          Pydantic request/response
  repositories/     data access — the only place that touches the session
  services/         business logic
  agents/           LangGraph graph, supervisor, specialists, verifier
  tools/            the agent's tool catalogue — one module per tool
  ingestion/        parsers, normalisers, chunkers, embedders
  retrieval/        Qdrant client, filters, ranking
  guardrails/       input and output validation
  clients/          Euri, S3, Cognito, LangSmith wrappers
```

**Dependency direction:** `api → services → repositories → models`. A router must never import a repository, and a repository must never import a service. Business logic in a route handler is a bug.

**Agent direction:** `agents → tools → {retrieval, repositories, clients}`. **A node in `agents/` must never import `retrieval/`, `repositories/`, or `clients/` directly** — if it needs data, it calls a tool. This is not style; it is what keeps every authorisation check in one auditable place.

## 4.1 Writing a tool

```python
class SearchArgs(BaseModel):
    """Model-supplied. Untrusted. Every field bounded."""
    query: str = Field(min_length=1, max_length=500)
    department: str | None = None          # a request, not a grant
    top_k: int = Field(default=8, ge=1, le=20)

@tool(name="search_knowledge_base", read_only=True, budget_cost=1)
async def search_knowledge_base(
    args: SearchArgs,
    *, ctx: TenantContext,                 # runtime-injected. Authoritative.
) -> ToolResult:
    dept = authorize_department(args.department, ctx)   # raises + audits on denial
    ...
```

Non-negotiable for every tool:

- `ctx` is **keyword-only and runtime-injected**. No model value ever becomes `ctx`.
- Authorisation happens inside the tool, trusting no upstream check.
- Arguments are a Pydantic model with explicit bounds; identifiers are UUID-typed.
- Returns a typed `ToolResult` whose content is delimited and escaped.
- **Failures return a typed error, never an empty result** — empty reads as "no evidence exists", turning an outage into a confident wrong refusal.
- Writes a `tool_invocations` row, including on denial.
- Read-only. A write-capable tool needs explicit instruction and a threat review.

## 5. FastAPI

- Routers are thin: validate, delegate to a service, shape the response.
- Dependency injection for auth, DB sessions, and clients — never module-level globals for request state.
- Explicit `response_model` on every route.
- Explicit status codes: `201` for creation, `202` for accepted async work, `204` for deletion.
- Register domain exceptions with handlers that map them to HTTP; never raise `HTTPException` from a service.
- Configuration via one `Settings` object (`pydantic-settings`), loaded once, **failing fast at startup on missing required keys**. A service that boots with a missing secret and fails at 3 a.m. is worse than one that refuses to boot.

## 6. Database

- Async sessions only. One session per request, injected as a dependency.
- **Repositories are the only code that touches a session.**
- **Every tenant-scoped query filters on `tenant_id` — no exceptions.** Enforce it in the repository base class so it cannot be forgotten at a call site. A missing filter is a data breach, not a bug.
- Parameterised queries only. Never build SQL by string concatenation, even for "internal" values.
- Prevent N+1 with `selectinload` / `joinedload`. Assert query counts in tests for hot paths.
- Migrations are **additive by default**. Dropping a table or column requires an explicit, separate instruction.
- Every migration has a working `downgrade()`.
- Transactions are explicit. Commit at the service boundary, not inside repositories.

## 7. Errors

- Define a domain hierarchy: `EkbaError` → `NotFoundError`, `AuthorizationError`, `ValidationError`, `ExternalServiceError`, `GuardrailViolation`.
- **Never swallow an exception.** `except: pass` is prohibited. If recovery is intentional, log it with context and explain why in a comment.
- Catch narrowly. Bare `except Exception` only at the outermost boundary, where it must log and re-raise or convert.
- **Production error responses are generic.** Detail goes to logs, keyed by correlation ID. Stack traces, SQL, and internal paths never reach a client.
- Unauthorised access to an existing resource returns `404`, not `403` — do not confirm existence to someone who cannot see it.

## 8. Logging

- Structured JSON via `structlog`. Never `print`.
- Every log line carries `correlation_id`, and `tenant_id` and `user_id` where known.
- **Never log secrets, tokens, full JWTs, presigned URLs, PII, or document content.** Redact at the logger, not at each call site — call sites will be forgotten.
- Levels: `DEBUG` local only · `INFO` lifecycle events · `WARNING` recoverable degradation · `ERROR` failed operations · `CRITICAL` data-integrity or security events.

## 9. External services

Every outbound call gets: an explicit timeout · retry with exponential backoff **and jitter** · a circuit breaker · a typed response model · metrics for latency and failure.

**Retry only idempotent operations.** Retrying a non-idempotent call because it timed out is how duplicates are born.

**A failed dependency degrades explicitly — it never fabricates.** If Qdrant is down, the correct behaviour is an error. Answering from parametric knowledge because retrieval failed is the single worst thing this system can do.

## 10. Security in code

- Secrets come from Secrets Manager via `Settings`. Never hard-coded, never defaulted to a real value.
- No `eval`, `exec`, `pickle` on untrusted data, or `subprocess` with `shell=True`.
- Validate at the boundary; trust internally. Every Pydantic model at an edge has explicit constraints — `max_length`, `ge`, `le`, patterns.
- `secrets` module for tokens, never `random`.
- Compare secrets with `hmac.compare_digest`, never `==`.

## 11. Style

- Names say what things are. `chunks` not `data`; `retrieve_authorized_chunks` not `get_stuff`.
- Functions do one thing. Past ~50 lines, ask what's hiding in there.
- **Comments explain why, not what.** The code says what. Comment the non-obvious constraint, the surprising business rule, the reason for the workaround.
- Guard clauses over nested conditionals.
- No commented-out code. Git remembers.
- No TODOs without a tracking reference.

## 12. Definition of done

```bash
ruff check backend && ruff format --check backend
mypy backend
pytest backend -q --cov=app --cov-fail-under=80
```

All three green, run for real. Reporting a gate as passing without running it is the one unrecoverable failure mode — it makes every other claim untrustworthy.
