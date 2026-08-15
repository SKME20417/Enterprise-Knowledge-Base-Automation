"""Gateway client behaviour, with the network faked."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.clients.euri import CircuitBreaker, EuriClient
from app.core.config import Settings
from app.core.exceptions import GatewayAuthError, GatewayUnavailableError

BASE = "https://gateway.test/api/v1/euri"


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def _chat_body(model: str, content: str = "ok", tool_calls: list[dict] | None = None) -> dict:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 1,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content, "tool_calls": tool_calls},
                "finish_reason": "tool_calls" if tool_calls else "stop",
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
    }


def _embedding_body(model: str, items: list[tuple[int, list[float]]]) -> dict:
    return {
        "object": "list",
        "model": model,
        "data": [{"object": "embedding", "index": idx, "embedding": vec} for idx, vec in items],
        "usage": {"prompt_tokens": 7, "total_tokens": 7},
    }


@respx.mock
async def test_premium_403_falls_over_to_next_model() -> None:
    """An empty wallet is an operational condition, not a user error.

    The request must still be answered, by a non-premium model, with
    `fallback_used` recorded so the cost ledger stays honest.
    """
    settings = _settings(euri_max_retries=0)
    route = respx.post(f"{BASE}/chat/completions")
    route.side_effect = [
        httpx.Response(
            403,
            json={
                "error": {
                    "message": "Insufficient wallet balance. This is a premium model "
                    "that requires wallet credits. Please top up your wallet.",
                    "type": "forbidden",
                    "code": "permission_denied",
                }
            },
        ),
        httpx.Response(200, json=_chat_body("gpt-4.1-mini")),
    ]

    client = EuriClient(settings)
    try:
        result = await client.chat(model="gpt-4.1", messages=[{"role": "user", "content": "hi"}])
    finally:
        await client.aclose()

    assert result.content == "ok"
    assert result.usage.fallback_used is True
    assert result.usage.model == "gpt-4.1-mini"
    assert route.call_count == 2


@respx.mock
async def test_non_premium_model_does_not_fall_over() -> None:
    """Fallback exists for wallet gating. A non-premium 403 is a real error."""
    settings = _settings(euri_max_retries=0)
    respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(
            403, json={"error": {"message": "Forbidden", "type": "forbidden"}}
        )
    )
    client = EuriClient(settings)
    try:
        with pytest.raises(GatewayAuthError):
            await client.chat(model="gpt-4.1-mini", messages=[{"role": "user", "content": "x"}])
    finally:
        await client.aclose()


@respx.mock
async def test_tool_calls_are_returned_unparsed() -> None:
    """Arguments stay a raw string — validation belongs to the tool layer."""
    settings = _settings(euri_max_retries=0)
    respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json=_chat_body(
                "gpt-4.1",
                content=None,
                tool_calls=[
                    {
                        "id": "call_abc",
                        "type": "function",
                        "function": {
                            "name": "search_knowledge_base",
                            "arguments": '{"query":"leave policy","department":"HR"}',
                        },
                    }
                ],
            ),
        )
    )
    client = EuriClient(settings)
    try:
        result = await client.chat(
            model="gpt-4.1", messages=[{"role": "user", "content": "x"}], allow_fallback=False
        )
    finally:
        await client.aclose()

    assert result.finish_reason == "tool_calls"
    assert len(result.tool_calls) == 1
    call = result.tool_calls[0]
    assert call.id == "call_abc"
    assert call.name == "search_knowledge_base"
    assert isinstance(call.arguments, str)  # deliberately not parsed here


@respx.mock
async def test_usage_and_cost_are_captured() -> None:
    settings = _settings(euri_max_retries=0)
    respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, json=_chat_body("gpt-4.1-nano"))
    )
    client = EuriClient(settings)
    try:
        result = await client.chat(
            model="gpt-4.1-nano", messages=[{"role": "user", "content": "x"}]
        )
    finally:
        await client.aclose()

    assert result.usage.input_tokens == 100
    assert result.usage.output_tokens == 50
    assert result.usage.estimated_cost > 0
    assert result.usage.pricing_version
    assert result.usage.latency_ms >= 0


@respx.mock
async def test_embeddings_are_ordered_by_index_not_response_position() -> None:
    """The API contract is the `index` field.

    Trusting response order instead would silently attach every vector to the
    wrong chunk — a corruption that produces plausible-looking wrong citations
    rather than an obvious failure.
    """
    settings = _settings(euri_max_retries=0)
    respx.post(f"{BASE}/embeddings").mock(
        return_value=httpx.Response(
            200,
            # Deliberately shuffled.
            json=_embedding_body(
                "text-embedding-3-small",
                [(2, [3.0]), (0, [1.0]), (1, [2.0])],
            ),
        )
    )
    client = EuriClient(settings)
    try:
        result = await client.embed(["first", "second", "third"])
    finally:
        await client.aclose()

    assert result.vectors == [[1.0], [2.0], [3.0]]


@respx.mock
async def test_embedding_count_mismatch_raises() -> None:
    settings = _settings(euri_max_retries=0)
    respx.post(f"{BASE}/embeddings").mock(
        return_value=httpx.Response(
            200, json=_embedding_body("text-embedding-3-small", [(0, [1.0])])
        )
    )
    client = EuriClient(settings)
    try:
        with pytest.raises(GatewayUnavailableError, match="count mismatch"):
            await client.embed(["a", "b"])
    finally:
        await client.aclose()


async def test_empty_embed_batch_makes_no_request() -> None:
    client = EuriClient(_settings())
    try:
        result = await client.embed([])
    finally:
        await client.aclose()
    assert result.vectors == []
    assert result.usage.input_tokens == 0


@respx.mock
async def test_retryable_error_is_retried_then_succeeds() -> None:
    settings = _settings(euri_max_retries=2)
    route = respx.post(f"{BASE}/chat/completions")
    route.side_effect = [
        httpx.Response(429, json={"error": {"message": "slow down", "type": "rate_limit"}}),
        httpx.Response(200, json=_chat_body("gpt-4.1-mini")),
    ]
    client = EuriClient(settings)
    try:
        result = await client.chat(
            model="gpt-4.1-mini", messages=[{"role": "user", "content": "x"}]
        )
    finally:
        await client.aclose()
    assert result.content == "ok"
    assert route.call_count == 2


@respx.mock
async def test_non_retryable_error_is_not_retried() -> None:
    settings = _settings(euri_max_retries=3)
    route = respx.post(f"{BASE}/chat/completions")
    route.mock(
        return_value=httpx.Response(
            401, json={"error": {"message": "Invalid or inactive API key", "type": "auth"}}
        )
    )
    client = EuriClient(settings)
    try:
        with pytest.raises(GatewayAuthError):
            await client.chat(
                model="gpt-4.1-mini",
                messages=[{"role": "user", "content": "x"}],
                allow_fallback=False,
            )
    finally:
        await client.aclose()
    assert route.call_count == 1


class TestCircuitBreaker:
    def test_opens_after_threshold(self) -> None:
        breaker = CircuitBreaker(failure_threshold=3)
        assert breaker.is_open is False
        for _ in range(3):
            breaker.record_failure()
        assert breaker.is_open is True

    def test_success_resets_the_count(self) -> None:
        breaker = CircuitBreaker(failure_threshold=3)
        breaker.record_failure()
        breaker.record_failure()
        breaker.record_success()
        breaker.record_failure()
        assert breaker.is_open is False

    def test_half_opens_after_cooldown(self) -> None:
        breaker = CircuitBreaker(failure_threshold=1, reset_after_seconds=0.0)
        breaker.record_failure()
        # Cooldown elapsed, so one probe is allowed through.
        assert breaker.is_open is False
