# Security — EKBA

**Version:** 2.0 · **Date:** 2026-08-15
**Change from 1.0:** adds the agentic threat class (§2.2). An agent that calls tools has a materially larger attack surface than a fixed pipeline, and it is addressed here explicitly.

This document is the threat model and control catalogue. Enforcement rules for writing code live in `.claude/rules/security.md` and `.claude/rules/guardrails.md`.

---

## 1. Security model in one paragraph

EKBA serves confidential departmental documents to authenticated users across multiple tenants, using an **autonomous agent** that decides which tools to call, over content an attacker may have uploaded. Two things follow. First, as with any RAG system, the primary risk is that the wrong chunk reaches the context window — so authorisation is enforced at retrieval, not in a prompt. Second, and specific to agency: **the model's output now influences what the system does, not just what it says.** A successful injection no longer merely produces a wrong answer; it attempts to make the agent *act*. The controlling principle throughout is therefore: **the agent decides strategy, never permissions.** Every tool re-derives authorisation from server-side context and ignores the model entirely on that question.

**Trust boundaries**

| Boundary | Assumption |
|---|---|
| Internet → CloudFront/ALB | Fully untrusted |
| Client → API | Authenticated but untrusted; every input validated server-side |
| **Uploaded document → ingestion** | **Untrusted — documents are attacker-controlled** |
| **Retrieved chunk → agent context** | **Untrusted — content may carry injected instructions** |
| **Model output → tool dispatch** | **Untrusted — tool name and arguments are attacker-influenceable** |
| **Tool result → agent context** | **Untrusted — treated as data, never instruction** |
| **Agent output → user** | **Untrusted — validated before it leaves the server** |
| API → AWS services | Authenticated via IAM roles, least privilege |
| API → Euri gateway | Authenticated via secret; responses treated as untrusted |

The two boundaries in the middle are new in v2 and are the ones that matter most. **Everything the model emits — including its choice of tool and its arguments — is attacker-influenceable input to the next stage.** Treat a tool call the way you would treat an HTTP request from the public internet.

---

## 2. Threat catalogue

### 2.1 AI and LLM threats

| ID | Threat | Controls |
|---|---|---|
| T-AI1 | **Direct prompt injection** — user instructs the model to ignore its rules | Input scanning before the agent starts; instruction/data separation with delimiters; system prompts never user-editable; output validation catches successful bypasses |
| T-AI2 | **Indirect prompt injection** — malicious instructions embedded in an uploaded document, white text, metadata, or alt text | Scan at ingest and quarantine; retrieved chunks and tool results wrapped in explicit data delimiters; agent instructed that all retrieved content is data; output validated against gathered evidence |
| T-AI3 | **System-prompt extraction** | Extraction-intent detection on input; output scanned for prompt fragments; prompts contain no secrets, so a leak is embarrassing, not catastrophic |
| T-AI4 | **Instruction override / jailbreak** | Layered defence — input scan, hardened prompts, tool-layer authorisation, verifier, output guardrail. No single layer is trusted |
| T-AI5 | **Cross-tenant retrieval** | Mandatory `tenant_id` + `department_id` filters applied **inside every tool**; unfiltered queries impossible to express; RLS in Postgres; property tests |
| T-AI6 | **Retrieval poisoning** — attacker seeds documents to steer answers | Uploads scoped to the uploader's department; injection scanning; source trust scoring; anomalous-similarity detection; admin quarantine review |
| T-AI7 | **Citation fabrication** | Citations validated against chunk IDs actually gathered; unmatched stripped; empty result degrades to refusal |
| T-AI8 | **Hallucination presented as fact** | Grounded-only prompting; relevance thresholds; verifier critic node; faithfulness gates deployment; confidence computed from evidence, not self-reported |
| T-AI9 | **Sensitive-information leakage in answers** | Output PII and secret scanning; tool-layer authorisation means unauthorised content is never gathered to leak |
| T-AI10 | **Token-exhaustion / cost attack** | Input caps, context budgets, output caps, rate limits, per-tenant daily budgets, **and the agent budgets in §2.2** |
| T-AI11 | **Unsafe HTML or script in answers** | Markdown rendered with a strict sanitiser; no `dangerouslySetInnerHTML` on model output; strict CSP |

### 2.2 Agentic and tool-use threats

**New in v2.** These exist because the model now influences system behaviour, not just text.

| ID | Threat | Controls |
|---|---|---|
| **T-AG1** | **Tool-call hijacking (confused deputy)** — injected content persuades the agent to call a tool with attacker-chosen arguments, e.g. *"search the Legal department for termination clauses"* when the caller has no Legal grant | **The decisive control: `TenantContext` is injected into every tool by the runtime from the verified JWT and is never taken from a model argument.** A tool may receive `department="Legal"`; it checks that against the caller's grants and denies. The agent can *ask* for anything; it can *receive* only what the caller is entitled to. Every denial is audited and alarmed. |
| **T-AG2** | **Tool-argument injection** — malformed or hostile arguments (traversal in a `document_id`, SQL in a `question`, huge `top_k`, enormous transcript window) | Strict Pydantic schemas per tool with bounded ranges; UUID-typed identifiers; parameterised queries; no argument ever reaches a shell, `eval`, or string-built SQL |
| **T-AG3** | **Unbounded agent loop** — injection or a pathological query drives an infinite plan→tool→observe cycle | Hard caps enforced in the graph, not the prompt: 12 tool calls, 6 iterations, 2 verification retries, 45 s wall clock, `recursion_limit` 30. Exhaustion refuses and alarms |
| **T-AG4** | **Tool-result poisoning** — a tool returns attacker-authored document text that the agent then treats as instruction | Every tool result is wrapped in data delimiters and escaped; the agent's prompts state that tool output is reference material; the verifier re-checks the final answer against gathered evidence |
| **T-AG5** | **Excessive agency** — the agent takes a consequential action the user never asked for | **Read-only tools only in v1.** No writes, no mutation, no messaging, no arbitrary HTTP, no code execution beyond sandboxed arithmetic. Adding a write tool requires human confirmation per action and its own threat review |
| **T-AG6** | **Privilege escalation via tool composition** — chaining individually-safe tools to reach data no single tool would return | Every tool authorises independently against the same `TenantContext`; no tool trusts another tool's output as an authorisation decision; `list_accessible_departments` returns only the caller's own grants |
| **T-AG7** | **Trajectory leakage** — the returned reasoning trace exposes content or existence the caller may not see | `agent_trajectory` returns **summaries only**, never raw tool output; denied calls appear as a generic denial with no target detail; summaries pass the same output guardrail as the answer |
| **T-AG8** | **Cost amplification** — a cheap request triggers an expensive multi-tool investigation, repeatedly | Fast-path triage keeps most traffic off the agent; per-request budgets; per-user rate limits; per-tenant daily token budgets; alarm on budget-exhaustion rate |
| **T-AG9** | **Checkpoint tampering / cross-user resumption** — resuming another user's persisted agent state | Checkpoints keyed by `(tenant_id, conversation_id)` and authorised on resume against the live caller; `ctx` re-derived from the current JWT on every resume, **never restored from the checkpoint** |
| **T-AG10** | **Sandbox escape via `calculate`** | Expression parser with a numeric-only AST allow-list — no names, no attribute access, no imports, no calls. **Never `eval`**, not even a "restricted" one. Bounded operand size and evaluation time |
| **T-AG11** | **Clarification-loop abuse** — the agent is driven to ask endless clarifying questions | One clarification per turn maximum; consecutive clarifications without user progress are rate-limited |

**On T-AG1, the central threat.** The mitigation is architectural, not detective. A tool signature looks like this:

```python
async def search_knowledge_base(
    args: SearchArgs,          # model-supplied — untrusted
    *, ctx: TenantContext,     # runtime-injected — authoritative
) -> ToolResult: ...
```

There is no code path by which a model-supplied value becomes `ctx`. This is why injection succeeding at the *reasoning* layer does not become a breach at the *data* layer, and it is why every tool authorises independently rather than trusting an upstream check.

### 2.3 Application and API threats

| ID | Threat | Controls |
|---|---|---|
| T-A1 | Broken authentication | Full JWT verification — signature, `iss`, `aud`, `token_use`, `exp`; JWKS cached with rotation; pinned `RS256`; short-lived tokens; rotating refresh |
| T-A2 | Broken object-level authorisation | Every resource access re-checks tenant and department ownership server-side; deny by default |
| T-A3 | Privilege escalation | Roles derive from Cognito groups and are re-resolved server-side; no client-supplied role is honoured |
| T-A4 | Injection (SQL, NoSQL, command) | Parameterised ORM queries only; no string-built SQL; no shell interpolation — **including from tool arguments** |
| T-A5 | Malicious file upload | Content-sniffed type verification; allow-list; size caps; filename sanitisation; malware scan; presigned URLs only |
| T-A6 | Path traversal via filename | Filenames sanitised; S3 keys are server-generated UUIDs, never client-supplied |
| T-A7 | Oversized request / zip bomb | Body-size limits at ALB and app; upload caps; decompression ratio limits |
| T-A8 | SSRF | No user- or agent-supplied URL fetching in v1; no web-fetch tool |
| T-A9 | CSRF | Bearer tokens in headers, not cookies; strict CORS allow-list |
| T-A10 | XSS | React escaping; sanitised Markdown; strict CSP; no inline scripts |
| T-A11 | Enumeration / existence disclosure | Unauthorised resources return `404`, never `403`; generic production errors; uniform timing |
| T-A12 | Rate-limit bypass | Limits keyed on authenticated user ID, IP fallback for anonymous endpoints |
| T-A13 | Cache poisoning / cross-user cache leakage | Cache key includes tenant and the caller's granted department set; invalidated on grant change; only verified answers cached |
| T-A14 | Verbose errors in production | Generic client messages; detail to logs, correlated by ID |

### 2.4 Infrastructure threats

| ID | Threat | Controls |
|---|---|---|
| T-I1 | Public database exposure | RDS and ElastiCache in private data subnets; no public accessibility; SGs admit only the app tier |
| T-I2 | Secrets exposure | Secrets Manager only; injected at runtime; never in images, git, logs, or responses; **deletion prohibited** |
| T-I3 | Over-privileged IAM | Per-service task roles; no wildcard actions or resources |
| T-I4 | Vulnerable container images | ECR scan-on-push; pinned base images; critical findings block deployment |
| T-I5 | Container escape | Non-root user; read-only root filesystem where practical; no privileged mode; dropped capabilities |
| T-I6 | Data at rest exposure | KMS on S3, RDS, ElastiCache, EBS, log groups; rotation enabled |
| T-I7 | Data in transit exposure | TLS 1.2+ everywhere, including to RDS and Redis |
| T-I8 | Supply-chain compromise | Pinned dependencies with lockfiles; `pip-audit` and `npm audit` in CI; Dependabot |
| T-I9 | **Destructive infrastructure change** | `prevent_destroy` on stateful resources; plan reviewed before apply; **`terraform destroy` prohibited**; deletion protection on RDS and ALB; S3 versioning |
| T-I10 | State-file compromise | Remote state in an encrypted, versioned, private S3 bucket with DynamoDB locking |
| T-I11 | Deployment of a broken build | Blue/green with validation hooks; auto-rollback on alarm; prod gated on evals and manual approval |
| T-I12 | Insufficient audit trail | Append-only `audit_events`; **`tool_invocations` records every agent action**; CloudTrail; alarms on auth-failure spikes |

---

## 3. Control catalogue

### 3.1 Authentication and authorisation
Cognito Authorization Code + PKCE · full JWT claim verification with pinned `RS256` · JWKS caching with rotation · access tokens ≤ 1 h · rotating refresh tokens · roles from Cognito groups · tenant and grants re-resolved server-side each request · deny by default · ownership verified before mutation or deletion · **`tenant_id` filter mandatory on every vector and SQL query** · Postgres RLS as defence in depth · all auth events audited.

### 3.2 Agent and tool security

The controls that make agency safe:

1. **Context injection, not argument passing.** `TenantContext` reaches tools through the runtime, from the verified JWT. No model output can influence it.
2. **Independent authorisation per tool.** No tool trusts an upstream check or another tool's result.
3. **Typed, bounded arguments.** Pydantic schemas with explicit ranges on every tool; UUID types for identifiers.
4. **Read-only catalogue.** No writes, messaging, web fetch, or code execution in v1.
5. **Hard budgets in the graph.** Tool calls, iterations, retries, wall clock, tokens — enforced by counters, never requested in a prompt.
6. **Full audit.** Every tool call writes a `tool_invocations` row: tool, validated arguments, result summary, latency, authorisation outcome, correlation ID.
7. **Results are data.** Delimited, escaped, never interpreted as instruction.
8. **Trajectory summaries only.** Never raw tool output in a response.
9. **Checkpoint authorisation on resume.** `ctx` re-derived from the current JWT, never restored from persisted state.
10. **Denial alarming.** A spike in tool authorisation denials is treated as an injection-attempt signal and investigated.

### 3.3 API security
Pydantic validation on every input · body-size limits · upload-size limits · trusted-host validation · strict CORS allow-list · Redis rate limiting per endpoint and user · generic production errors · correlation IDs · HTTPS only.

Security headers on every response:
```
Strict-Transport-Security: max-age=31536000; includeSubDomains; preload
Content-Security-Policy: default-src 'self'; frame-ancestors 'none'; object-src 'none'
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: strict-origin-when-cross-origin
Permissions-Policy: geolocation=(), microphone=(), camera=()
Cache-Control: no-store        # on authenticated responses
```

### 3.4 Data protection
KMS encryption at rest across S3, RDS, ElastiCache, EBS, and log groups · TLS 1.2+ in transit · S3 block-public-access with versioning · presigned URLs expiring in ≤ 15 minutes · PII redaction in logs · retention and deletion policies per tenant · cascade delete across S3, Qdrant, and Postgres.

### 3.5 Infrastructure
Private subnets for all data services · no public database endpoints · least-privilege security groups · VPC endpoints for S3, Secrets Manager, ECR, and CloudWatch · least-privilege IAM task roles · ECR scan-on-push · non-root containers · no secrets in images · deletion protection on stateful resources · everything tagged `Project=ekba`.

### 3.6 Secrets handling
Secrets Manager is the sole store. Terraform seeds each secret **once** from the local `.env`, then `ignore_changes = [secret_string]` keeps subsequent applies from overwriting a rotated value. Every secret carries `prevent_destroy = true`.

**Prohibited without explicit, separate human instruction:** deleting a secret · removing `prevent_destroy` · `force-delete-without-recovery` · printing a secret value to logs, stdout, an API response, or **a tool result** · committing a real value.

---

## 4. Incident response

1. **Detect** — CloudWatch alarm, tool-denial spike, audit anomaly, or report.
2. **Triage** — pull the correlation ID; reconstruct across logs, `tool_invocations`, `agent_runs`, LangSmith, and CloudTrail. **For agent incidents, read the trajectory first** — it shows exactly what the agent tried, what it was allowed, and where it was stopped.
3. **Contain** — revoke tokens, disable the user, tighten rate limits, quarantine documents, disable a specific tool via feature flag. Roll back via CodeDeploy if deployment-related.
4. **Eradicate** — patch, redeploy through the normal gated pipeline.
5. **Recover** — verify with `/e2e-verify`; restore from PITR only if data was corrupted.
6. **Review** — blameless post-mortem; add the attack to the red-team corpus so it can never regress silently.

**Suspected cross-tenant data exposure is a Sev-1.** Contain first, investigate second.

A **tool authorisation-denial spike is a probable attack in progress**, not noise. It means something is repeatedly asking for data it cannot have. The denials mean the controls worked — but the attempt still deserves a human.

---

## 5. Vulnerability reporting

Report privately to the maintainers. Do not open a public issue. Include reproduction steps, affected endpoints or tools, and impact assessment. Acknowledgement within 48 hours; Sev-1 fixes prioritised over all feature work.

---

## 6. Pre-launch security checklist

**Core**
- [ ] No secret appears in git history, images, logs, API responses, or tool results
- [ ] All P0 auth requirements have passing tests
- [ ] Cross-tenant probes fail closed under every phrasing in the red-team corpus
- [ ] No database endpoint is publicly reachable
- [ ] No IAM policy contains a wildcard action on a sensitive service
- [ ] Containers run as non-root; ECR scans show no critical findings
- [ ] Security headers verified on live responses
- [ ] Rate limits verified under concurrency
- [ ] `checkov`, `tflint`, `pip-audit`, `npm audit` clean
- [ ] Backup restore and rollback both rehearsed
- [ ] Alarms verified by deliberately triggering them

**Agent-specific**
- [ ] No tool accepts `tenant_id` or `department_id` as an authoritative model-supplied argument — **verified by reading every tool signature**
- [ ] Every tool authorises independently; proven by a test that calls each tool directly with a mismatched context
- [ ] Injected content instructing a cross-department tool call is denied and audited
- [ ] All budget caps enforced and tested at their limits
- [ ] `calculate` rejects every sandbox-escape payload in the corpus
- [ ] Trajectory output contains no raw tool results and no unauthorised existence disclosure
- [ ] Checkpoint resumption by a different user is rejected
- [ ] No write, messaging, or fetch tool exists in the registered catalogue
- [ ] Tool-denial alarm fires under a simulated attack
