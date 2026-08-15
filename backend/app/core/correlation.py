"""Correlation IDs.

One ID per request, echoed to the client and attached to every log line. It is
the thread that lets a single request be reconstructed across the API response,
CloudWatch logs, ALB logs, tool invocations, and the LangSmith trace.
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar

import structlog
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

HEADER_NAME = "X-Correlation-ID"

# ContextVar rather than request state: workers, background tasks, and tool
# calls need the same ID without threading a parameter through every signature.
_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)


def get_correlation_id() -> str | None:
    return _correlation_id.get()


def set_correlation_id(value: str) -> None:
    _correlation_id.set(value)


def new_correlation_id() -> str:
    return str(uuid.uuid4())


def _sanitize(raw: str) -> str | None:
    """Accept a client-supplied ID only if it is a well-formed UUID.

    The value is echoed back in a response header and written into logs, so an
    unvalidated one is a header-injection and log-forging vector.
    """
    try:
        return str(uuid.UUID(raw.strip()))
    except (ValueError, AttributeError):
        return None


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    """Assign a correlation ID to every request and bind it to the logger."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get(HEADER_NAME)
        correlation_id = (_sanitize(incoming) if incoming else None) or new_correlation_id()

        set_correlation_id(correlation_id)
        structlog.contextvars.bind_contextvars(correlation_id=correlation_id)
        try:
            response = await call_next(request)
        finally:
            structlog.contextvars.unbind_contextvars("correlation_id")

        response.headers[HEADER_NAME] = correlation_id
        return response
