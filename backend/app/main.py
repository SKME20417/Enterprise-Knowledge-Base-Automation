"""FastAPI application factory and process lifecycle."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.v1.router import api_router
from app.clients.euri import EuriClient
from app.core.config import Settings, get_settings
from app.core.correlation import CorrelationIdMiddleware, get_correlation_id
from app.core.exceptions import AuthenticationError, EkbaError
from app.core.jwt import JWKSCache, TokenVerifier
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestLoggingMiddleware, SecurityHeadersMiddleware
from app.core.startup import validate_configured_models
from app.db.session import create_engine, create_session_factory

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings

    client = EuriClient(settings)
    app.state.euri = client

    engine = create_engine(settings)
    app.state.db_engine = engine
    app.state.session_factory = create_session_factory(engine)

    # A dedicated client for JWKS: reusing the gateway client would couple an
    # auth outage to a model-provider outage.
    http_client = httpx.AsyncClient(timeout=10.0)
    app.state.http_client = http_client
    app.state.jwks = JWKSCache(settings, http_client)
    app.state.token_verifier = TokenVerifier(settings, app.state.jwks)

    if not settings.auth_configured:
        # Loud, because every authenticated route will 401 until this is set.
        logger.warning(
            "cognito_not_configured",
            impact="all authenticated endpoints will reject every request",
        )

    if settings.validate_models_on_startup:
        # Deliberately not caught: an unresolvable model must stop the process.
        await validate_configured_models(client, settings)
    else:
        logger.warning("model_validation_skipped", reason="validate_models_on_startup=false")

    logger.info("application_started", environment=settings.environment)
    try:
        yield
    finally:
        await client.aclose()
        await http_client.aclose()
        await engine.dispose()
        logger.info("application_stopped")


def _register_exception_handlers(app: FastAPI, settings: Settings) -> None:
    @app.exception_handler(EkbaError)
    async def handle_domain_error(_request: Request, exc: EkbaError) -> JSONResponse:
        logger.warning(
            "domain_error",
            error_type=type(exc).__name__,
            detail=exc.message,
            **exc.context,
        )
        body: dict[str, Any] = {
            "error": exc.client_message,
            "correlation_id": get_correlation_id(),
        }
        # Internal detail is safe to expose in dev and never in production.
        if not settings.is_production:
            body["detail"] = exc.message

        headers = (
            {"WWW-Authenticate": 'Bearer realm="ekba"'}
            if isinstance(exc, AuthenticationError)
            else None
        )
        return JSONResponse(status_code=exc.status_code, content=body, headers=headers)

    @app.exception_handler(Exception)
    async def handle_unexpected(_request: Request, exc: Exception) -> JSONResponse:
        # Log the full exception, return nothing useful to the caller.
        logger.exception("unhandled_exception", error_type=type(exc).__name__)
        body: dict[str, Any] = {
            "error": "An internal error occurred.",
            "correlation_id": get_correlation_id(),
        }
        if not settings.is_production:
            body["detail"] = str(exc)
        return JSONResponse(status_code=500, content=body)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(level=settings.log_level, json_output=settings.is_production)

    app = FastAPI(
        title="Enterprise Knowledge-Base Automation",
        version="0.1.0",
        description="Multi-tenant, department-scoped, multimodal agentic RAG platform.",
        # No interactive docs in production — the schema is a map of the surface.
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings

    # Middleware runs bottom-up, so correlation IDs are established first and
    # are therefore available to everything above.
    app.add_middleware(SecurityHeadersMiddleware, production=settings.is_production)
    app.add_middleware(RequestLoggingMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,  # explicit list; '*' is rejected in config
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"],
        expose_headers=["X-Correlation-ID"],
        max_age=600,
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_hosts)
    app.add_middleware(CorrelationIdMiddleware)

    _register_exception_handlers(app, settings)
    app.include_router(api_router)
    return app


app = create_app()
