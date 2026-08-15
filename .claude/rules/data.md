# Rules — Data, Schema, Chunking, Metadata

---

## 1. Principles

1. **`tenant_id` is on everything.** Every tenant-scoped table, every vector payload, every cache key, every log line, every S3 prefix. A record that cannot prove which tenant owns it is a liability.
2. **Raw files are immutable.** The original bytes in S3 are never modified. Derived artefacts are separate objects. If parsing improves next year, reprocessing must be possible from source.
3. **Everything is versioned.** Documents, chunks, prompts, embedding models. When an answer is disputed six months from now, you need to know exactly what produced it.
4. **Deletion is complete.** Removing a document removes its S3 objects, its vectors, and its rows. Orphaned vectors remain answerable — a "deleted" document that still answers questions is a compliance failure.
5. **Metadata earns its place.** Every field is either filtered on, cited from, or used for invalidation. Fields kept "just in case" become fields nobody maintains.

---

## 2. Relational schema

Fifteen tables — the ten from the brief, plus `departments` and `user_departments` (department-level RBAC is unimplementable without them), plus three for the agent:

`tenants` · `departments` · `users` · `user_departments` · `documents` · `ingestion_jobs` · `conversations` · `messages` · `request_usage` · `user_feedback` · `prompt_releases` · `audit_events` · **`agent_runs`** · **`tool_invocations`** · **`agent_checkpoints`**

| Agent table | Contents |
|---|---|
| `agent_runs` | One row per invocation — plan, iterations, tool-call count, verdict, budget consumption, path taken (fast vs agent) |
| `tool_invocations` | One row per tool call — tool, **validated** arguments, result summary, latency, authorisation outcome, correlation ID. Written on denials too |
| `agent_checkpoints` | LangGraph durable state, keyed `(tenant_id, conversation_id)`, authorised on resume |

`tool_invocations` is what makes an agent debuggable and auditable in production. When an answer is disputed months later, the question is never "what did the model say" — it is "what did it look at, and was it allowed to." Store validated arguments, never raw model output, and store result *summaries*, never full results.

**`agent_checkpoints` never stores `TenantContext`.** Grants can be revoked between turns; context is always re-derived from the live JWT on resume.

### Conventions
- UUIDv7 primary keys — time-sortable, no enumeration, no cross-shard collisions.
- `created_at` and `updated_at` are `TIMESTAMPTZ NOT NULL`, always UTC. Never a naive timestamp.
- Soft delete (`deleted_at`) on `documents` and `users`; hard delete everywhere else.
- Foreign keys always constrained, with deliberate `ON DELETE` behaviour.
- Enums as Postgres enum types, mirrored by Python `StrEnum`.
- Monetary values `NUMERIC(12,6)` — never float. Floating-point cost accumulation drifts, and it drifts in whichever direction is most embarrassing.
- Money-adjacent and token counts are `BIGINT`.

### Indexing
- Every tenant-scoped table: composite index leading with `tenant_id`.
- `documents`: `(tenant_id, department_id, status)`, `(tenant_id, checksum)` for dedupe.
- `request_usage`: `(tenant_id, created_at DESC)` for cost reporting.
- `audit_events`: `(tenant_id, created_at DESC)`, `(correlation_id)`.
- `messages`: `(conversation_id, created_at)`.

Add an index when a query needs it, and record which query in the migration comment. Unexplained indexes are never removed because nobody knows what breaks.

### Integrity
- RLS enabled on tenant-scoped tables as defence in depth behind application filtering.
- `audit_events` is **append-only** — no `UPDATE`, no `DELETE` grants. An audit log that can be edited is not an audit log.
- Unique constraint on `(tenant_id, checksum, document_version)`.
- Check constraints on enums, non-negative tokens, and non-negative cost.

### Migrations
Additive by default. New columns are nullable or defaulted. Dropping a table or column requires an explicit, separate instruction. Every migration has a working `downgrade()`. Test both directions before commit. Never edit a migration that has been applied anywhere — write a new one.

---

## 3. S3 layout

```
s3://ekba-{env}-documents/
  {tenant_id}/{department_id}/{document_id}/
    raw/{original_filename}          immutable original
    derived/text.md                  normalised text
    derived/pages/{n}.png            rendered pages
    derived/transcript.json          timestamped transcript
    derived/tables/{n}.md            extracted tables
```

Keys are **server-generated from UUIDs**, never from a client-supplied filename — the original name is stored as metadata. This makes filename-based path traversal structurally impossible rather than dependent on a sanitiser being correct.

Versioning on, SSE-KMS, public access blocked, lifecycle rules to Infrequent Access after 90 days.

---

## 4. Chunking

**Targets:** 800 tokens · 120-token overlap · 50-token minimum (merge into neighbour) · 2 000-token hard maximum.

**Strategy — structure first, then size.** Split on headings, then paragraphs, then sentences. Never split mid-sentence. Never split mid-table when the table fits a chunk; when it must split, **repeat the header row in every fragment** — a table fragment without headers is unanswerable data pretending to be information.

**Preserve context.** Each chunk carries its heading path (`Leave Policy > Parental Leave > Eligibility`) so the retrieved fragment is interpretable standing alone. A chunk that reads *"Employees must apply 30 days in advance"* is useless without knowing what they're applying for.

Per modality: PDFs chunk within page boundaries where possible so `page_number` stays exact · transcripts chunk on speaker turns and topic shifts, carrying `timestamp_start_ms` and `timestamp_end_ms` · spreadsheets chunk on row groups with headers repeated · code and config chunk on logical blocks.

---

## 5. Vector payload

Every Qdrant point carries:

| Field | Type | Purpose |
|---|---|---|
| `document_id` | uuid | Identity |
| `chunk_id` | uuid | Citation resolution — **the only ID a citation may reference** |
| `document_name` | string | Human-readable citation label |
| `page_number` | int? | Deep link |
| `source_uri` | string | S3 URI of the original |
| `owner_id` | uuid | Delete authorisation |
| `tenant_id` | uuid | **Mandatory filter — indexed** |
| `department_id` | uuid | **Mandatory filter — indexed** |
| `document_version` | int | Version pinning |
| `checksum` | string | Dedupe, invalidation |
| `created_at` | int (epoch ms) | Recency, retention |
| `modality` | enum | `text`/`table`/`image`/`audio`/`video` |
| `language` | string | ISO 639-1 |
| `timestamp_start_ms` | int? | Media deep link |
| `heading_path` | string? | Context restoration |
| `trust_score` | float | Poisoning defence |

`tenant_id` and `department_id` have **payload indexes** in Qdrant. Without them, filtered search degrades badly at scale — and a slow filter is the kind of thing someone eventually proposes removing.

**Vectors are 1536-dimensional** (`text-embedding-3-small` via the Euri gateway — see `docs/euri-gateway.md`). Embed in batches; the endpoint returns vectors in request order, so zip them back by `index`, never by assumption. Record `embedding_model` and `embedding_version` on every document: a model change requires a full re-index, and you need to know what was embedded with what to run that migration incrementally.

**Collection:** one per environment, **1536 dimensions**, tenant separation by payload filter. Cosine distance. HNSW (`m=16`, `ef_construct=128`). Re-embedding on model change is a versioned migration, not an in-place update — and it means re-indexing every tenant's entire corpus, so treat the embedding model as a decision with a high switching cost.

---

## 6. Cache keys

```
sha256(
  normalized_question | tenant_id | sorted(granted_department_ids) |
  kb_version | prompt_version | model | temperature | top_p
)
```

Normalisation: lowercase, collapse whitespace, strip trailing punctuation. Nothing more aggressive — stemming or synonym folding merges questions with genuinely different answers.

**The department set is part of the key, and this is not optional.** Two users with different grants must never share an entry, or the cache silently becomes an access-control bypass — the worst kind of vulnerability, because it only appears under specific user pairings and looks like a performance feature.

`kb_version` increments on any document change within scope, which invalidates affected entries wholesale. TTL 24 h. Semantic near-miss threshold 0.97.

---

## 7. Metering

One `request_usage` row per model call: `model`, `input_tokens`, `output_tokens`, `estimated_cost`, `latency_ms`, `cache_hit`, `route_selected`, `fallback_used`, `tenant_id`, `user_id`, `prompt_version`, `trace_id`, `correlation_id`.

Costs come from a **versioned pricing table committed to the repo**, with the pricing version recorded on the row. Seed it from `GET /models` (which returns live `inputPriceUsdPerMillion` / `outputPriceUsdPerMillion`), but **never compute cost from a live lookup** — when prices change, historical rows must keep their original basis or past bills become unexplainable. Refresh the table as a reviewed commit.

`text-embedding-3-small` reports exact per-token usage. Some gateway models do not — `gemini-embedding-001` returns a flat 500 tokens for any input, which is why it was rejected. **Before adopting any new model, verify its `usage` varies with input size.** A cost ledger built on a constant is not a ledger.

Cache hits are recorded too, with zero tokens. Cache hit ratio is only measurable if misses and hits are both counted.

---

## 8. Retention and privacy

Configurable per tenant. Default: documents indefinite until deleted · conversations 12 months · `request_usage` 24 months · `audit_events` 24 months minimum · logs 90 days.

Deleting a document cascades to S3 objects (all versions), Qdrant points, `documents`, `ingestion_jobs`, and cache entries — within 60 seconds. Deleting a user anonymises their conversations rather than dropping them, preserving audit integrity.

PII is redacted in logs, never in stored documents. Export and deletion are supported per tenant for GDPR-style requests.

---

## 9. Data quality

Every ingestion job records chunk count, token count, extraction confidence, and detected language. Alarm on anomalies — a 200-page PDF that yields four chunks means extraction failed silently, which is worse than failing loudly, because the document now appears searchable and simply never matches.

Reconcile Postgres, Qdrant, and S3 nightly: every non-deleted document has vectors, every vector has a live document, every document has its S3 object. Report drift; never auto-delete on mismatch — a reconciliation bug that deletes data is far more expensive than one that files a report.
