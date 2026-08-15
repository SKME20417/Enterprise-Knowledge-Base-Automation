"""Domain exception hierarchy.

Services raise these; the API layer maps them to HTTP. A service must never
raise `HTTPException` — that would couple business logic to the transport and
make the same code unusable from a worker or a CLI.
"""

from __future__ import annotations

from typing import Any


class EkbaError(Exception):
    """Base for every deliberate error in this system."""

    #: HTTP status the API layer maps this to.
    status_code: int = 500
    #: Message safe to return to a client. Detail stays in logs.
    client_message: str = "An internal error occurred."

    def __init__(self, message: str | None = None, **context: Any) -> None:
        self.message = message or self.__class__.__name__
        self.context = context
        super().__init__(self.message)


class NotFoundError(EkbaError):
    status_code = 404
    client_message = "Resource not found."


class AuthenticationError(EkbaError):
    status_code = 401
    client_message = "Authentication required."


class AuthorizationError(EkbaError):
    """Caller is authenticated but not permitted.

    Note the API layer renders this as 404, not 403, for tenant-scoped
    resources: confirming that something exists is itself a disclosure.
    """

    status_code = 403
    client_message = "Not permitted."


class ValidationError(EkbaError):
    status_code = 422
    client_message = "Request validation failed."


class RateLimitError(EkbaError):
    status_code = 429
    client_message = "Rate limit exceeded."


class GuardrailViolationError(EkbaError):
    """Input or output tripped a safety control."""

    status_code = 400
    client_message = "Request could not be processed."


class ExternalServiceError(EkbaError):
    """A dependency failed. Never degrade to an ungrounded answer — surface it."""

    status_code = 502
    client_message = "An upstream service is unavailable."


# --------------------------------------------------------------------------
# Gateway-specific. These drive retry and fallback policy, so the distinctions
# are behavioural rather than cosmetic.
# --------------------------------------------------------------------------
class GatewayError(ExternalServiceError):
    """Base for Euri AI gateway failures."""

    #: Whether retrying the identical request could plausibly succeed.
    retryable: bool = False


class GatewayAuthError(GatewayError):
    """401 — invalid or inactive API key. Retrying cannot help."""

    retryable = False
    client_message = "AI service configuration error."


class GatewayRequestError(GatewayError):
    """400 — malformed request or unknown model. A configuration bug."""

    retryable = False
    client_message = "AI service configuration error."


class GatewayCreditsExhaustedError(GatewayError):
    """403 — premium model with an empty wallet.

    Operationally distinct from every other error: the request is well-formed
    and the key is valid, but *this model* is unusable until someone tops up.
    The correct response is to fail over to the non-premium chain and alarm —
    not to retry, and not to surface a user-facing error.
    """

    retryable = False
    client_message = "AI service temporarily unavailable."


class GatewayRateLimitedError(GatewayError):
    """429 — back off and retry."""

    retryable = True
    status_code = 429
    client_message = "Service busy, please retry shortly."


class GatewayUnavailableError(GatewayError):
    """5xx or transport failure — retry with backoff."""

    retryable = True


class ModelNotAvailableError(EkbaError):
    """A configured model ID does not resolve at the gateway.

    Raised at startup so the process refuses to boot, rather than surfacing
    on a user's first request hours later.
    """

    status_code = 500
    client_message = "AI service configuration error."
