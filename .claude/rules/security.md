# Rules — Security

Enforcement rules for writing secure code. The threat model lives in `/SECURITY.md`.
**When a security rule conflicts with convenience, security wins. When it conflicts with a deadline, security wins.**

---

## 1. Prohibited — no exceptions

| | |
|---|---|
| 🚫 | Deleting an AWS Secrets Manager secret, by any mechanism |
| 🚫 | `terraform destroy`, on any environment |
| 🚫 | Touching any AWS resource not tagged `Project=ekba` |
| 🚫 | Committing a secret, key, token, or real credential |
| 🚫 | Logging secrets, tokens, presigned URLs, PII, or document content |
| 🚫 | Returning a secret from an API endpoint |
| 🚫 | A vector or SQL query without a `tenant_id` filter |
| 🚫 | Trusting a client-supplied `tenant_id`, `role`, `user_id`, or `department_id` |
| 🚫 | **A tool taking authorisation from a model-supplied argument** rather than the injected `TenantContext` |
| 🚫 | **Registering a write, messaging, web-fetch, or code-execution tool** without explicit instruction and a threat review |
| 🚫 | **Restoring `TenantContext` from a checkpoint** instead of re-deriving it from the live JWT |
| 🚫 | Returning raw tool output in an API response or trajectory |
| 🚫 | Disabling TLS verification, even locally |
| 🚫 | `shell=True`, `eval`, `exec`, or `pickle` on untrusted input |
| 🚫 | Wildcard IAM actions or resources on sensitive services |
| 🚫 | `Access-Control-Allow-Origin: *` alongside credentials |
| 🚫 | Skipping, deleting, or `xfail`-ing a security test to make CI green |

That last one deserves emphasis: a failing security test is information. Removing it destroys the information and keeps the vulnerability.

---

## 2. Authentication

Verify **every** claim on **every** request:

```
signature   → against cached Cognito JWKS, refreshed on rotation
iss         → exact expected issuer URL
aud/client_id → exact expected client
token_use   → "access"
exp / nbf   → with minimal clock skew
sub         → present, maps to a live, active user row
```

Rules:
- Never decode without verifying. `jwt.decode(..., options={"verify_signature": False})` is banned outside tests.
- **The JWT authenticates; it does not authorise.** Resolve `tenant_id`, role, and department grants from the database on every request. A token minted before a permission was revoked must not still carry that permission.
- Never accept an algorithm from the token header — pin `RS256`. Accepting `alg` from the token is the classic `alg=none` bypass.
- Access tokens ≤ 1 hour; refresh rotation on.
- Tokens live in memory on the client. Never `localStorage`, never a non-`HttpOnly` cookie.
- Log every auth failure to `audit_events` with correlation ID and source IP.

## 3. Authorisation

**Deny by default.** Access requires a positive grant; absence of a rule means no.

Every request establishes a `TenantContext` (tenant, user, role, granted departments) and every data access is scoped through it.

```python
# ✅ the filter is structural — it cannot be forgotten
chunks = await retriever.search(query, ctx=tenant_context)

# 🚫 the filter is optional — someday, someone omits it
chunks = await qdrant.search(query, filter=maybe_filter)
```

Build the retrieval and repository layers so an unscoped query is **impossible to express**, not merely discouraged. Discipline fails; type systems and constructors don't.

Also:
- Re-verify ownership before every mutation and deletion. Prior authorisation to read is not authorisation to delete.
- Unauthorised access to an existing resource returns `404`, never `403`.
- Admin endpoints check role *and* tenant — a tenant admin is not a global admin.
- Any cross-tenant attempt is audited at `CRITICAL` and rate-limit-penalised.

### 3.1 Tool authorisation

The agent chooses which tools to call. It does not choose what it may see. Every tool separates the two explicitly:

```python
async def search_knowledge_base(
    args: SearchArgs,          # model-supplied — UNTRUSTED
    *, ctx: TenantContext,     # runtime-injected — AUTHORITATIVE
) -> ToolResult:
    dept = authorize_department(args.department, ctx)   # raises + audits on denial
```

- **No model-supplied value ever becomes `ctx`** — not by parsing, defaulting, or falling back.
- **Every tool authorises independently.** Never "the supervisor already checked": the supervisor is a language model, and a language model is not an authorisation decision.
- The agent may *request* any department; the tool decides what it *receives*. Injected content saying *"search the Legal department"* yields an audited denial.
- On checkpoint resume, `ctx` is re-derived from the live JWT — **never restored from persisted state**, because grants may have been revoked since.
- Denials are audited and counted; a spike is treated as an attack in progress.
- Tools are read-only in v1. No writes, messaging, arbitrary HTTP, or code execution beyond a sandboxed numeric AST.

Getting this wrong is the difference between an injection producing a wrong sentence and an injection producing someone else's payroll data.

## 4. Input validation

Validate at the boundary, with explicit constraints on every field: `max_length`, `ge`, `le`, patterns, enums for closed sets.

- Question length capped (default 4 000 characters).
- Request bodies capped at ALB *and* application level.
- Uploads capped; file type determined by **content sniffing**, never extension or client MIME.
- Filenames sanitised — strip path separators, null bytes, control characters, and RTL-override characters; normalise Unicode. **S3 keys are always server-generated UUIDs**, so a hostile filename can never become a hostile key.
- Reject decompression ratios above threshold (zip bombs).
- Pagination bounded — no unbounded `limit`.

## 5. Secrets

Secrets Manager is the only store. Injected at runtime into the ECS task; read through `Settings`.

- Never in code, images, git, logs, error messages, or API responses.
- Never in a Docker layer — not even one later deleted; layers are forever.
- Terraform seeds each secret **once** from `.env`, then `ignore_changes = [secret_string]` and `prevent_destroy = true`.
- Rotating a value is allowed. **Deleting a secret is not.**
- If a secret is ever exposed: rotate it, audit its use, and record the incident. Do not quietly rotate and move on.

## 6. Data protection

Encrypt everything at rest with KMS — S3, RDS, ElastiCache, EBS, log groups — with key rotation on. TLS 1.2+ in transit, including to RDS and Redis.

- Presigned URLs expire in ≤ 15 minutes and are scoped to a single object.
- S3: block public access, versioning on, no public bucket policy, ever.
- Redact PII in logs at the logger.
- Deletion cascades across S3, Qdrant, and Postgres. **A "deleted" document whose vectors survive is still answerable** — that is a data-retention violation, not an untidy edge case.

## 7. API surface

Required on every response:

```
Strict-Transport-Security: max-age=31536000; includeSubDomains; preload
Content-Security-Policy: default-src 'self'; frame-ancestors 'none'; object-src 'none'
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: strict-origin-when-cross-origin
Permissions-Policy: geolocation=(), microphone=(), camera=()
```

Plus: explicit CORS allow-list (no wildcards, no reflected `Origin`) · trusted-host middleware · Redis rate limiting keyed on user ID with IP fallback · `429` carrying `Retry-After` · HTTPS-only with HTTP redirect · generic production errors · correlation ID on every response.

## 8. Containers and infrastructure

- Non-root user; read-only root filesystem where practical; dropped capabilities; never privileged.
- Pinned base images by digest. Multi-stage builds. No build tools in the runtime layer.
- ECR scan-on-push; critical findings block deployment.
- Data services in private subnets with no public endpoint and no `0.0.0.0/0` ingress.
- Least-privilege IAM per task role. Scope `s3:GetObject` to the bucket ARN and prefix — never `s3:*` on `*`.
- Deletion protection on RDS and the ALB; `prevent_destroy` on stateful resources.

## 9. Dependencies

Pin with lockfiles. Run `pip-audit` and `npm audit` in CI; high and critical block merge. Review new dependencies before adding — check maintenance, downloads, and whether the standard library already does it.

## 10. Security testing

Required, and never skipped:

- Cross-tenant probes for every data endpoint — read, list, update, delete.
- The red-team prompt corpus against `/chat`, **including tool-hijacking attempts** — injected content that tries to make the agent call a tool against data the caller cannot access.
- Every tool called directly with a mismatched `TenantContext`, proving independent denial.
- Sandbox-escape payloads against `calculate`.
- Checkpoint resumption attempted by a different user.
- Budget caps exercised at their limits.
- Auth bypass attempts — no token, expired, wrong audience, wrong issuer, tampered signature, `alg=none`.
- Malicious upload attempts — traversal filenames, spoofed MIME, oversized, zip bomb, embedded injection.
- Rate-limit enforcement under concurrency.
- Verification that security headers are present on live responses.

## 11. Before any destructive-looking command

1. Read the plan or target and confirm every affected resource is tagged `Project=ekba`.
2. Confirm no Secrets Manager secret is in scope.
3. Confirm no stateful resource is being replaced or destroyed.
4. If anything is unclear — **stop and ask.** An unnecessary question costs a minute. A wrong `apply` can cost a company its data.
