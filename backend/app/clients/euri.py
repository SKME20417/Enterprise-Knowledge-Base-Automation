"""Euri AI gateway client.

The gateway is OpenAI wire-compatible, so this wraps the official SDK rather
than hand-rolling HTTP. What it adds is the policy the SDK cannot know about:

* error classification — which failures are worth retrying and which are not
* premium fallback — a 403 means the wallet is empty, not that the user erred
* a circuit breaker, so a dead gateway fails fast instead of eating timeouts
* usage and cost capture on every call, for `request_usage`

Capabilities verified by live probe on 2026-08-15; see docs/euri-gateway.md.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

import openai
from openai import AsyncOpenAI
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

from app.clients.pricing import PRICING_VERSION, estimate_cost, is_premium
from app.core.config import Settings
from app.core.exceptions import (
    GatewayAuthError,
    GatewayCreditsExhaustedError,
    GatewayError,
    GatewayRateLimitedError,
    GatewayRequestError,
    GatewayUnavailableError,
)
from app.core.logging import get_logger

logger = get_logger(__name__)

# A 403 from this gateway means "premium model, empty wallet" — the request was
# valid and the key is good. Matched on substrings because the wording is not a
# stable contract.
_CREDITS_MARKERS = ("wallet balance", "wallet credits", "credit balance", "top up")

# The gateway returns HTTP 500 when it wraps an upstream 404 for an unknown
# model. That is a configuration bug, not a transient fault, so it must not be
# retried despite being a 5xx.
_NOT_TRANSIENT_5XX_MARKERS = ("does not exist", "not found", "is not supported", "404")


@dataclass(frozen=True, slots=True)
class ToolCall:
    """A tool call proposed by the model.

    `arguments` is the raw JSON string, deliberately unparsed. It is
    attacker-influenceable input and gets validated against the target tool's
    Pydantic schema in the tool layer — never trusted here.
    """

    id: str
    name: str
    arguments: str


@dataclass(frozen=True, slots=True)
class Usage:
    model: str
    input_tokens: int
    output_tokens: int
    estimated_cost: Decimal
    pricing_version: str
    latency_ms: int
    fallback_used: bool = False


@dataclass(frozen=True, slots=True)
class ChatResult:
    content: str | None
    tool_calls: list[ToolCall]
    finish_reason: str | None
    usage: Usage


@dataclass(frozen=True, slots=True)
class EmbeddingResult:
    vectors: list[list[float]]
    usage: Usage


@dataclass
class CircuitBreaker:
    """Trip after repeated failures so a dead dependency fails fast.

    Without this, every request pays the full timeout before failing, and the
    resulting pile-up of blocked coroutines turns one dead dependency into an
    unresponsive service.
    """

    failure_threshold: int = 5
    reset_after_seconds: float = 30.0
    _failures: int = field(default=0, init=False)
    _opened_at: float | None = field(default=None, init=False)

    @property
    def is_open(self) -> bool:
        if self._opened_at is None:
            return False
        if (time.monotonic() - self._opened_at) >= self.reset_after_seconds:
            # Half-open: allow one probe through.
            self._opened_at = None
            self._failures = 0
            return False
        return True

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self.failure_threshold and self._opened_at is None:
            self._opened_at = time.monotonic()
            logger.error("gateway_circuit_opened", failures=self._failures)


def _message_of(exc: openai.APIStatusError) -> str:
    try:
        body = exc.body
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                return str(err.get("message", ""))
        return str(exc)
    except Exception:  # pragma: no cover - defensive
        return str(exc)


def classify_error(exc: Exception) -> GatewayError:
    """Map a gateway failure onto our retry and fallback policy."""
    if isinstance(exc, openai.APITimeoutError | openai.APIConnectionError):
        return GatewayUnavailableError(f"gateway transport failure: {exc}")

    if isinstance(exc, openai.APIStatusError):
        status = exc.status_code
        message = _message_of(exc)
        lowered = message.lower()

        if status == 401:
            return GatewayAuthError(message or "invalid or inactive API key")
        if status == 403:
            if any(marker in lowered for marker in _CREDITS_MARKERS):
                return GatewayCreditsExhaustedError(message)
            return GatewayAuthError(message or "forbidden")
        if status == 429:
            return GatewayRateLimitedError(message or "rate limited")
        if 400 <= status < 500:
            return GatewayRequestError(message or f"bad request ({status})")
        if status >= 500:
            if any(marker in lowered for marker in _NOT_TRANSIENT_5XX_MARKERS):
                # Upstream 404 wrapped as a 500 — a config bug, never transient.
                return GatewayRequestError(message)
            return GatewayUnavailableError(message or f"gateway error ({status})")

    return GatewayUnavailableError(str(exc))


def _is_retryable(exc: BaseException) -> bool:
    return isinstance(exc, GatewayError) and exc.retryable


class EuriClient:
    """Async client for the Euri AI gateway."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = AsyncOpenAI(
            api_key=settings.euri_api_key.get_secret_value(),
            base_url=settings.euri_base_url,
            timeout=settings.euri_timeout_seconds,
            max_retries=0,  # retries are ours, so classification drives them
        )
        self._breaker = CircuitBreaker()

    async def aclose(self) -> None:
        await self._client.close()

    # ------------------------------------------------------------------ chat
    async def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        response_format: dict[str, str] | None = None,
        allow_fallback: bool = True,
    ) -> ChatResult:
        """One chat completion, with retry and premium fallback.

        On `GatewayCreditsExhaustedError` the configured non-premium chain is tried
        in order and `usage.fallback_used` is set, because the failure is an
        operational condition rather than anything the caller did wrong.
        """
        candidates = [model]
        if allow_fallback and is_premium(model):
            candidates += [m for m in self._settings.euri_fallback_chain if m != model]

        last_error: GatewayError | None = None
        for index, candidate in enumerate(candidates):
            try:
                return await self._chat_once(
                    model=candidate,
                    messages=messages,
                    tools=tools,
                    tool_choice=tool_choice,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format=response_format,
                    fallback_used=index > 0,
                )
            except GatewayCreditsExhaustedError as exc:
                last_error = exc
                logger.warning(
                    "gateway_credits_exhausted",
                    model=candidate,
                    next_model=candidates[index + 1] if index + 1 < len(candidates) else None,
                )
                continue

        raise last_error or GatewayUnavailableError("no model candidates available")

    async def _chat_once(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: str | dict[str, Any] | None,
        temperature: float,
        max_tokens: int | None,
        response_format: dict[str, str] | None,
        fallback_used: bool,
    ) -> ChatResult:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if tools:
            payload["tools"] = tools
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if response_format is not None:
            payload["response_format"] = response_format

        started = time.perf_counter()
        raw = await self._call(lambda: self._client.chat.completions.create(**payload))
        latency_ms = int((time.perf_counter() - started) * 1000)

        choice = raw.choices[0]
        message = choice.message
        tool_calls = [
            ToolCall(id=tc.id, name=tc.function.name, arguments=tc.function.arguments)
            for tc in (message.tool_calls or [])
        ]

        in_tokens = raw.usage.prompt_tokens if raw.usage else 0
        out_tokens = raw.usage.completion_tokens if raw.usage else 0

        return ChatResult(
            content=message.content,
            tool_calls=tool_calls,
            finish_reason=choice.finish_reason,
            usage=Usage(
                model=model,
                input_tokens=in_tokens,
                output_tokens=out_tokens,
                estimated_cost=estimate_cost(model, in_tokens, out_tokens),
                pricing_version=PRICING_VERSION,
                latency_ms=latency_ms,
                fallback_used=fallback_used,
            ),
        )

    # ------------------------------------------------------------ embeddings
    async def embed(
        self,
        texts: list[str],
        *,
        model: str | None = None,
        dimensions: int | None = None,
    ) -> EmbeddingResult:
        """Embed a batch. Vectors are returned in the order `texts` was given."""
        if not texts:
            return EmbeddingResult(
                vectors=[],
                usage=Usage(
                    model=model or self._settings.euri_embedding_model,
                    input_tokens=0,
                    output_tokens=0,
                    estimated_cost=Decimal("0.000000"),
                    pricing_version=PRICING_VERSION,
                    latency_ms=0,
                ),
            )

        chosen = model or self._settings.euri_embedding_model
        dims = dimensions or self._settings.euri_embedding_dimensions

        started = time.perf_counter()
        raw = await self._call(
            lambda: self._client.embeddings.create(model=chosen, input=texts, dimensions=dims)
        )
        latency_ms = int((time.perf_counter() - started) * 1000)

        # Order by the API's own `index`, never by response position — the
        # contract is the index field, and trusting position is the kind of
        # assumption that silently mismatches every vector to the wrong chunk.
        ordered = sorted(raw.data, key=lambda item: item.index)
        if len(ordered) != len(texts):
            raise GatewayUnavailableError(
                f"embedding count mismatch: sent {len(texts)}, received {len(ordered)}"
            )

        in_tokens = raw.usage.prompt_tokens if raw.usage else 0
        return EmbeddingResult(
            vectors=[item.embedding for item in ordered],
            usage=Usage(
                model=chosen,
                input_tokens=in_tokens,
                output_tokens=0,
                estimated_cost=estimate_cost(chosen, in_tokens, 0),
                pricing_version=PRICING_VERSION,
                latency_ms=latency_ms,
            ),
        )

    # ---------------------------------------------------------------- models
    async def list_models(self) -> list[str]:
        raw = await self._call(lambda: self._client.models.list())
        return [m.id for m in raw.data]

    # ------------------------------------------------------------- internals
    async def _call(self, operation: Any) -> Any:
        """Execute one gateway operation with breaker, retry, and classification."""
        if self._breaker.is_open:
            raise GatewayUnavailableError("gateway circuit breaker is open")

        attempts = self._settings.euri_max_retries + 1
        try:
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(attempts),
                wait=wait_exponential_jitter(initial=0.5, max=8.0),
                retry=retry_if_exception(_is_retryable),
                reraise=True,
            ):
                with attempt:
                    try:
                        result = await operation()
                    except (TimeoutError, openai.APIError) as exc:
                        raise classify_error(exc) from exc
        except GatewayError:
            self._breaker.record_failure()
            raise
        except Exception as exc:  # unexpected — still counts against the breaker
            self._breaker.record_failure()
            raise GatewayUnavailableError(str(exc)) from exc

        self._breaker.record_success()
        return result


HealthState = Literal["healthy", "unhealthy"]
