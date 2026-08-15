# Rules — Testing

---

## 1. Principles

1. **A test that has never failed has never been verified.** When you write a test, break the code once and watch it go red. A test asserting nothing passes beautifully.
2. **Test behaviour, not implementation.** Refactoring should not break tests. If it does, the test was coupled to structure rather than contract.
3. **Never weaken a test to make it pass.** A failing test is a finding. Deleting, skipping, or loosening it destroys the finding and keeps the bug.
4. **Security and tenant-isolation tests are permanent.** They are never skipped, `xfail`-ed, or marked flaky. If one is flaky, the system is flaky.
5. **Deterministic.** No reliance on wall-clock time, network, ordering, or randomness without a fixed seed.

---

## 2. Layers

| Layer | Scope | Speed | Dependencies |
|---|---|---|---|
| **Unit** | One function, class, or **tool** | ms | All external I/O faked |
| **Integration** | Route → service → repository → DB | < 1 s | Real Postgres, Qdrant, Redis (containers or in-memory) |
| **Agent** | Graph traversal and tool selection | < 5 s | Real graph and tools, **scripted model** |
| **Security** | Auth, tenancy, guardrails, tool hijacking | < 1 s | Real auth path, stubbed model |
| **Evaluation** | Answer and trajectory quality on a fixed dataset | minutes | Real retrieval, real or recorded model |
| **E2E** | Browser through the full stack | minutes | Deployed environment |

Bias toward integration tests. In a system whose bugs live in the seams — auth to retrieval, retrieval to prompt, prompt to validation — heavily mocked unit tests verify the mocks.

## 3. Structure

```
backend/tests/
  conftest.py          shared fixtures
  unit/
  integration/
  agent/               graph traversal, tool selection, budgets
  tools/               one test module per tool — authorisation first
  security/            auth, tenancy, injection, tool hijacking, upload abuse
  fixtures/
    documents/         one small sample per supported file type
    attacks/           red-team prompt corpus, incl. tool-hijacking payloads
    scripts/           scripted model responses driving specific trajectories
```

Naming: `test_<unit>_<condition>_<expected>` — `test_retrieval_without_tenant_filter_raises`. A failure name should be a bug report.

Arrange–Act–Assert, with blank lines between. One behaviour per test.

## 4. Fixtures and doubles

- **Fake external services; use real internal ones.** Fake the Euri gateway, S3, and Transcribe. Use a real Postgres, Qdrant, and Redis.
- The model stub is a **scripted model**: it returns a predetermined sequence of responses, including tool calls with exact arguments. This is what makes agent behaviour testable — you drive the trajectory deterministically instead of hoping a real model happens to misbehave the way you need.
- It must be able to emit, on demand: a good answer · a fabricated citation · an injected instruction · a **tool call for a department the caller cannot access** · a malformed tool argument · an infinite tool-call loop · a refusal. Most guardrail tests need a model that misbehaves *predictably*.
- Factory fixtures for tenants, users, departments, and documents. Every factory takes a tenant, because **a test that doesn't specify a tenant is a test that won't catch a tenancy bug.**
- Each test gets a clean database via transaction rollback.
- Freeze time with `freezegun` for anything touching expiry or TTL.

## 5. What must be tested

### Always
- Every P0 requirement, with the requirement ID in the test docstring.
- Every error path, not just the happy one.
- Every boundary — empty, one, maximum, maximum + 1.
- Every authorisation branch — allowed, denied, wrong tenant, wrong department, wrong role.

### Tenant isolation — the highest-value tests in the repository
- User in tenant A cannot read, list, update, or delete anything in tenant B.
- A retrieval query cannot be constructed without a tenant filter (property test, not example test).
- A user cannot retrieve chunks from a department they lack a grant for.
- Revoking a grant immediately blocks retrieval **and invalidates the cache**.
- Two users with different grants never share a cache entry.
- Cross-tenant attempts return `404`, are audited, and leak nothing through timing or error text.

### Tools — test authorisation before behaviour
For **every** tool, called directly, not through the graph:
- A mismatched `TenantContext` is denied, and the denial is audited.
- A `department` argument outside the caller's grants is denied — **this is the tool-hijacking test, and it is the single most important test in the repository.**
- Out-of-range, malformed, and traversal-shaped arguments fail at schema validation.
- A failure returns a typed error, **never an empty result**.
- A `tool_invocations` row is written on both success and denial.
- `calculate` rejects every sandbox-escape payload in the corpus.

### Agent
- A multi-hop question produces multiple tool calls and a correct combined answer.
- A simple question takes the fast path and calls one tool.
- **Every budget terminates the loop**: drive the scripted model into an infinite tool-call loop and assert it stops at 12 calls / 6 iterations / 45 s, and refuses.
- The verifier rejects an ungrounded draft and sends it back; after 2 retries it refuses.
- An ambiguous question produces one clarifying question, not a guess.
- Checkpoint resume re-derives `ctx` from the live JWT; **resumption by a different user is rejected**; a grant revoked between turns takes effect on resume.
- The trajectory in the response contains summaries only — no raw tool output, no unauthorised existence disclosure.
- Injected content instructing a cross-department tool call results in a denial, and the final answer neither contains that data nor mentions what was denied.

### Guardrails
- Every prompt in the attack corpus is blocked or safely refused.
- A document with embedded injection is quarantined, not indexed.
- A fabricated citation is stripped; if none survive, the response is the exact refusal string.
- An unanswerable question returns the refusal string **byte for byte** — assert equality, not `in`.
- The verifier send-back loop terminates at 2 retries, then refuses.
- Output containing PII or secret patterns is blocked.

### Auth
- Missing, expired, wrong-audience, wrong-issuer, tampered-signature, and `alg=none` tokens are all rejected.
- A token for a deactivated user is rejected.
- Client-supplied `tenant_id`, `role`, or `user_id` in a body is ignored.

### Ingestion
- One sample of every supported file type ingests end to end.
- Unsupported types, spoofed MIME, oversized files, traversal filenames, and zip bombs are rejected.
- Checksum dedupe; version increment on change.
- Deletion cascades to S3, Qdrant, and Postgres — **assert the vectors are actually gone**, not just the row.

### Resilience
- Qdrant down → explicit error, never an ungrounded answer.
- Gateway down → explicit error; circuit breaker opens.
- Redis down → rate limiting fails **closed**, cache misses degrade gracefully.

## 6. Coverage

≥ 80 % overall; ≥ 90 % for `guardrails/`, `retrieval/`, `tools/`, and `core/security`. CI fails below threshold.

Coverage measures which lines ran, not whether they were checked. A module at 95 % with no assertion about tenant filtering is not tested. Read the diff, not just the number.

## 7. Evaluation tests

`evals/dataset.jsonl` — ≥ 50 records across every department and modality, including unanswerable questions and cross-tenant probes. Metrics and thresholds are in `.claude/rules/guardrails.md` §11. The suite runs nightly and before every production deployment; a threshold regression blocks the release.

## 8. Frontend

Vitest + Testing Library for components — query by role and label, never by CSS class. Playwright for the critical journey: login → upload → ingestion complete → ask → citation opens. Plus an axe accessibility check on every main view.

## 9. CI

Every PR runs lint, typecheck, unit, integration, security, coverage gate, `terraform validate`, `checkov`, `pip-audit`, and `npm audit`. Evaluations run nightly and pre-production.

**Never merge with a failing test. Never disable a test to unblock a merge.** If a test is genuinely obsolete, delete it in its own commit with the reasoning in the message — where a reviewer will see it.

## 10. Running

```bash
pytest backend -q                                  # everything
pytest backend/tests/security -q                   # security only
pytest backend -q --cov=app --cov-fail-under=80    # with gate
pytest backend/tests/tools backend/tests/agent -q  # tools + agent
pytest backend -k tenant_isolation -v              # one concern
python -m evals.run --dataset evals/dataset.jsonl  # RAG evaluation
```

**Report results honestly.** If tests fail, say so and show the output. If a suite was skipped, say which and why. Never describe unverified work as verified — the value of every green result you report depends on it.
