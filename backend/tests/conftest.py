"""Shared test fixtures.

No test touches the real gateway. Network behaviour is faked with `respx` so
the suite is deterministic and runs offline.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings, get_settings

TEST_ENV = {
    "EURI_API_KEY": "euri-test-key-not-real",
    "EURI_BASE_URL": "https://gateway.test/api/v1/euri",
    "ENVIRONMENT": "dev",
    "LOG_LEVEL": "WARNING",
    "VALIDATE_MODELS_ON_STARTUP": "false",
    # Starlette's test client sends Host: testserver.
    "TRUSTED_HOSTS": "testserver,localhost,127.0.0.1",
    "CORS_ALLOWED_ORIGINS": "http://localhost:5173",
}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Isolate every test from the developer's real .env and shell environment."""
    for key in list(os.environ):
        if key.startswith(("EURI_", "AGENT_", "COGNITO_", "LANGSMITH_", "AWS_", "QDRANT_")):
            monkeypatch.delenv(key, raising=False)
    for key, value in TEST_ENV.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[AsyncClient]:
    """An HTTP client bound to the real ASGI app, exercising all middleware."""
    from app.main import create_app

    app = create_app(settings)
    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as http_client,
        app.router.lifespan_context(app),
    ):
        yield http_client
