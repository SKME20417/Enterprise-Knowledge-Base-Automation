# Euri AI Gateway — Integration Reference

**Verified by live probe on 2026-08-15.** Every capability below was tested against the real API, not read from documentation. Where behaviour contradicted the original project brief, the verified behaviour wins and the contradiction is called out.

> **Credentials.** The key used for probing was supplied in chat and is therefore compromised — rotate it. No real key appears in this repository. `EURI_API_KEY` lives in `.env` locally (gitignored) and in AWS Secrets Manager in every deployed environment.

---

## 1. Endpoint surface

Base URL: `https://api.euron.one/api/v1/euri`

| Endpoint | Method | Status |
|---|---|---|
| `/chat/completions` | POST | ✅ Verified — OpenAI-compatible |
| `/embeddings` | POST | ✅ Verified — OpenAI-compatible |
| `/models` | GET | ✅ Verified — returns catalogue **with pricing and a `premium` flag** |

Auth: `Authorization: Bearer <EURI_API_KEY>`, `Content-Type: application/json`.

The wire format is OpenAI-compatible, so the official `openai` Python SDK works by pointing `base_url` at the gateway. **Prefer that over hand-rolled `requests`** — it gives typed responses, retries, and streaming parsing for free.

```python
from openai import AsyncOpenAI
client = AsyncOpenAI(api_key=settings.euri_api_key,
                     base_url="https://api.euron.one/api/v1/euri")
```

---

## 2. Verified capabilities

### 2.1 Chat completions — all green

| Capability | Result |
|---|---|
| Basic completion | ✅ Returns `id`, `object`, `created`, `model`, `choices`, `usage` |
| **Tool calling** | ✅ `finish_reason: "tool_calls"`, correct `function.name`, valid JSON `arguments`, `call_…` IDs |
| **Tool-result round trip** | ✅ `role: "tool"` + `tool_call_id` accepted; model answers from the injected result |
| **Forced `tool_choice`** | ✅ `{"type":"function","function":{"name":…}}` honoured |
| **Parallel tool calls** | ✅ Two calls returned in a single response |
| `response_format: json_object` | ✅ Returns valid parseable JSON |
| Streaming | ✅ SSE `data:` frames, terminates with `[DONE]` |
| **Usage in stream** | ✅ Final frame carries full `usage`, including `prompt_tokens_details.cached_tokens` |

**This validates the agent architecture.** Tool calling, multi-turn tool results, forced tool choice, and parallel calls all work — the LangGraph supervisor/`ToolNode` design in `ARCHITECTURE.md` §5–6 is buildable on this gateway as specified. Had tool calling been absent, the entire agent design would have needed replacing with prompt-parsed pseudo-tools.

Streaming returning `usage` is what makes FR-O1 (meter every call) achievable on the streaming path without a second token-counting pass.

### 2.2 Tool calling works on every routing tier

Verified emitting a correct tool call:

`gpt-4.1` · `gpt-4.1-mini` · `gpt-4.1-nano` · `gemini-2.5-flash` · `llama-3.3-70b-versatile`

This is what makes the §4 routing table viable: cheap models can drive triage and verification without losing tool-calling capability, giving a ~20× cost spread across the graph.

### 2.3 Embeddings

| Capability | Result |
|---|---|
| String input | ✅ |
| **List input (batching)** | ✅ Verified 5 vectors from one call, ordered by `index` |
| **`dimensions` truncation** | ✅ Verified 3072 → 1536 and 1536 → 768 |
| Per-token `usage` | ✅ on `text-embedding-*` — ❌ on `gemini-embedding-001` (see §3.2) |

---

## 3. Two findings that change the spec

### 3.1 `gemini-embedding-2-preview` is unavailable on this key

```
HTTP 403 — "Insufficient wallet balance. This is a premium model that
            requires wallet credits. Please top up your wallet."
```

The model the brief specified **cannot be called**. It is flagged `premium: true` in `/models` and gated behind wallet credits. Notably `gpt-4.1` is *also* `premium: true` and **does** work on this key, so premium gating is per-model, not a blanket tier — which means availability can change without warning and the client needs a fallback path (§6).

### 3.2 `gemini-embedding-001` works, but its metering is broken

It returns 3072-dimensional vectors and supports `dimensions` truncation. But its token accounting is unusable:

| Input | Reported usage |
|---|---|
| 1 short string (~1 token) | `{prompt_tokens: 0, total_tokens: 500}` |
| 1 long string (~400 tokens) | `{prompt_tokens: 0, total_tokens: 500}` |
| Batch of 5 short strings | `{prompt_tokens: 0, total_tokens: 500}` |

A flat 500 regardless of actual input, with `prompt_tokens` always 0. It also carries no published pricing in `/models`.

That breaks **FR-O1** (record real input tokens per call) and **NFR-C4** (cost per query must be measurable per tenant). A cost ledger built on a constant is not a cost ledger. Compare `text-embedding-3-small`, which reports 1 / 401 / 5 tokens for the same three inputs — honest, per-token, auditable.

### 3.3 Decision: `text-embedding-3-small` is the embedding model of record

| Model | Dims | $/M input | Premium | Metering | Verdict |
|---|---|---|---|---|---|
| **`text-embedding-3-small`** | **1536** | **$0.02** | no | ✅ exact | **Chosen** |
| `text-embedding-3-large` | 3072 | $0.13 | no | ✅ exact | Fallback if recall proves insufficient |
| `text-embedding-ada-002` | 1536 | $0.10 | no | ✅ exact | Superseded — 5× the cost of 3-small |
| `gemini-embedding-001` | 3072 | unpublished | no | ❌ flat 500 | Rejected — unmeterable |
| `gemini-embedding-2-preview` | — | $0.20 | **YES** | — | **Unavailable — 403** |

Rationale, in order of weight:

1. **It works on this key.** The specified model does not.
2. **Honest metering**, which the cost and observability requirements depend on.
3. **Cheapest by 5×**, and 10× cheaper than the originally specified model. Across a 1M-chunk corpus at ~800 tokens per chunk (~800M tokens), that is roughly **$16 versus $160** for one full index build — and re-indexing happens on every embedding-model change.
4. **1536 dims halves vector storage and speeds search** versus 3072, and `dimensions` truncation is available if it needs to shrink further.

**This supersedes the brief's "Gemini embedding model" choice.** That choice originally rested on the belief that Gemini embeddings ingest image, audio, and video natively — which they do not (see `ARCHITECTURE.md` §4.1; all modalities are normalised to text before embedding). With that rationale gone, there is no remaining argument for a model that costs 10× more, can't be called, and can't be metered.

---

## 4. Model routing (verified IDs and live prices)

Prices are USD per million tokens, read from `/models` on 2026-08-15.

| Graph node | Model | In | Out | Why |
|---|---|---|---|---|
| `triage` | `gpt-4.1-nano` | 0.10 | 0.40 | Cheap classification on every request |
| `verifier` | `gpt-4.1-nano` | 0.10 | 0.40 | Structured grounding check, high volume |
| Fast-path answer | `gpt-4.1-mini` | 0.40 | 1.60 | Simple lookups, most traffic |
| Specialist tool loops | `gpt-4.1-mini` | 0.40 | 1.60 | Tool selection verified at this tier |
| `supervisor` | `gpt-4.1` | 2.00 | 8.00 | Planning quality drives everything downstream |
| `synthesise` | `gpt-4.1` | 2.00 | 8.00 | The answer the user actually reads |
| Injection classifier | `llama-guard-4-12b` | 0.20 | 0.20 | Purpose-built safety classifier — see §5 |
| Embeddings | `text-embedding-3-small` | 0.02 | 0.00 | §3.3 |

**Non-premium fallback chain** (`premium: false`, so wallet-independent):
`gpt-4.1-mini` → `llama-3.3-70b-versatile` ($0.59/$0.79) → `openai/gpt-oss-20b` ($0.075/$0.30). All verified to emit tool calls except where noted; validate before promoting one into the chain.

Indicative cost per answered query with this routing: **~$0.005 fast path, ~$0.02 agent path**. The fast-path ratio target in NFR-P1a (≥ 60 %) is therefore a cost control, not only a latency one — routing everything through the agent would roughly quadruple spend per query.

**Cost is computed from a versioned pricing table in the repo, not from live `/models` calls.** Prices change; historical `request_usage` rows must keep their original basis or past bills become unexplainable (`.claude/rules/data.md` §7). Refresh the table deliberately, as a reviewed commit.

## 5. `llama-guard-4-12b` — a purpose-built guardrail model

The catalogue includes Meta's Llama Guard at **$0.20/M in and out**, non-premium. It is a safety classifier, not a chat model.

This directly serves `.claude/rules/guardrails.md` §4 layer 3 — "classifier scoring for intent when heuristics are ambiguous" — which was previously an unresolved dependency. Use it for the input injection classifier and as a second opinion in the output guardrail. It does not replace the deterministic checks; it is the graded layer behind them.

## 6. Error handling — verified shapes

| Condition | HTTP | Body | Retry? |
|---|---|---|---|
| Premium model, no credits | **403** | `error.code: "permission_denied"`, "Insufficient wallet balance" | **No — fail over to the non-premium chain and alarm** |
| Invalid key | **401** | `error.code: "invalid_api_key"` | No — alarm immediately |
| Unknown model | **400** | `error.type: "invalid_request_error"` | No — configuration bug |
| Upstream model missing | **500** | wraps an upstream 404 | No — configuration bug |

All errors share the shape `{"error": {"message", "type", "code"}, "success": false, "statusCode"}`.

Client rules:

- **Only 429 and 5xx-that-aren't-wrapped-404s are retryable.** Retrying a 403 or 401 burns latency and achieves nothing.
- A **403 on a premium model is an operational event, not a user error** — it means the wallet is empty and every request using that model is failing. Fail over to the non-premium chain, record `fallback_used: true` in `request_usage`, and alarm. This is exactly the fallback the brief asked for; it now has a concrete trigger.
- Exponential backoff with jitter and a circuit breaker on the retryable classes.
- A gateway failure **never degrades to an ungrounded answer** — it surfaces as an explicit error (NFR-R6).

## 7. Configuration keys

```bash
# .env  — gitignored. Real values live in AWS Secrets Manager.
EURI_API_KEY=euri-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
EURI_BASE_URL=https://api.euron.one/api/v1/euri

EURI_MODEL_TRIAGE=gpt-4.1-nano
EURI_MODEL_VERIFIER=gpt-4.1-nano
EURI_MODEL_FAST=gpt-4.1-mini
EURI_MODEL_SPECIALIST=gpt-4.1-mini
EURI_MODEL_SUPERVISOR=gpt-4.1
EURI_MODEL_SYNTHESIS=gpt-4.1
EURI_MODEL_GUARD=llama-guard-4-12b
EURI_EMBEDDING_MODEL=text-embedding-3-small
EURI_EMBEDDING_DIMENSIONS=1536
EURI_FALLBACK_CHAIN=gpt-4.1-mini,llama-3.3-70b-versatile,openai/gpt-oss-20b
```

Model IDs are configuration, not constants — the catalogue changes and premium availability shifts. Pin them in `Settings`, validate at startup against `GET /models`, and **fail fast on a model ID that no longer resolves** rather than discovering it on the first user request.

## 8. Reproducing this verification

Probe scripts live outside the repo (they take a live key). The integration test suite must cover, against a recorded or live gateway:

- Tool calling emits a valid call with parseable arguments
- A `role: "tool"` message round-trips and grounds the answer
- Streaming terminates with `[DONE]` and yields `usage`
- Embedding batch returns vectors in request order
- `dimensions` truncation returns exactly the requested size
- A 403 triggers fallover and sets `fallback_used`
- A 401 does not retry

Re-run before every production deployment. Gateway capabilities are external state; **the assumption "tool calling works" deserves a test, not a memory** — the entire agent stops functioning if it silently regresses.
