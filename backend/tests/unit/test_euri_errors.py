"""Gateway error classification drives retry and fallback policy.

Getting these wrong is expensive in both directions: retrying a 403 burns
latency for nothing, and *not* retrying a transient 5xx turns a blip into a
user-visible failure.

The status/message shapes below were captured from the live gateway on
2026-08-15 (docs/euri-gateway.md §6).
"""

from __future__ import annotations

import httpx
import openai
import pytest

from app.clients.euri import classify_error
from app.core.exceptions import (
    GatewayAuthError,
    GatewayCreditsExhaustedError,
    GatewayRateLimitedError,
    GatewayRequestError,
    GatewayUnavailableError,
)


def _status_error(status: int, message: str) -> openai.APIStatusError:
    request = httpx.Request("POST", "https://gateway.test/chat/completions")
    body = {"error": {"message": message, "type": "x", "code": "y"}}
    response = httpx.Response(status, json=body, request=request)
    return openai.APIStatusError(message, response=response, body=body)


def test_403_wallet_message_is_credits_exhausted() -> None:
    """The real 403 text. Must fail over, never retry, never surface to the user."""
    exc = classify_error(
        _status_error(
            403,
            "Insufficient wallet balance. This is a premium model that requires "
            "wallet credits. Please top up your wallet.",
        )
    )
    assert isinstance(exc, GatewayCreditsExhaustedError)
    assert exc.retryable is False


def test_403_without_wallet_wording_is_auth_error() -> None:
    exc = classify_error(_status_error(403, "Forbidden"))
    assert isinstance(exc, GatewayAuthError)
    assert not isinstance(exc, GatewayCreditsExhaustedError)


def test_401_is_auth_error_and_not_retryable() -> None:
    exc = classify_error(_status_error(401, "Invalid or inactive API key"))
    assert isinstance(exc, GatewayAuthError)
    assert exc.retryable is False


def test_400_unknown_model_is_request_error() -> None:
    exc = classify_error(_status_error(400, 'Model "no-such-model" is not supported.'))
    assert isinstance(exc, GatewayRequestError)
    assert exc.retryable is False


def test_429_is_retryable() -> None:
    exc = classify_error(_status_error(429, "Too many requests"))
    assert isinstance(exc, GatewayRateLimitedError)
    assert exc.retryable is True


def test_plain_500_is_retryable() -> None:
    exc = classify_error(_status_error(500, "internal server error"))
    assert isinstance(exc, GatewayUnavailableError)
    assert exc.retryable is True


@pytest.mark.parametrize(
    "message",
    [
        "404 The model `text-embedding-004` does not exist or you do not have access to it.",
        "404 models/gemini-embedding-exp is not found for API version v1main, or is not supported",
    ],
)
def test_500_wrapping_upstream_404_is_not_retried(message: str) -> None:
    """The gateway returns 500 when it wraps an upstream 404.

    Retrying a configuration error three times just multiplies the latency of
    a failure that was never going to succeed.
    """
    exc = classify_error(_status_error(500, message))
    assert isinstance(exc, GatewayRequestError)
    assert exc.retryable is False


def test_timeout_and_connection_errors_are_retryable() -> None:
    request = httpx.Request("POST", "https://gateway.test/x")
    for raw in (
        openai.APITimeoutError(request=request),
        openai.APIConnectionError(request=request),
    ):
        exc = classify_error(raw)
        assert isinstance(exc, GatewayUnavailableError)
        assert exc.retryable is True
