"""Configuration validation and fail-fast startup."""

from __future__ import annotations

import httpx
import pytest
import respx
from pydantic import ValidationError as PydanticValidationError

from app.clients.euri import EuriClient
from app.core.config import Settings
from app.core.exceptions import ModelNotAvailableError
from app.core.startup import validate_configured_models

BASE = "https://gateway.test/api/v1/euri"


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def _models_body(ids: list[str]) -> dict:
    return {
        "object": "list",
        "data": [{"id": i, "object": "model", "created": 1, "owned_by": "test"} for i in ids],
    }


class TestSettings:
    def test_missing_api_key_prevents_construction(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """No API key means the process must not start."""
        monkeypatch.delenv("EURI_API_KEY", raising=False)
        with pytest.raises(PydanticValidationError):
            Settings(_env_file=None)  # type: ignore[call-arg]

    def test_wildcard_cors_origin_is_rejected(self) -> None:
        """'*' with credentials is a cross-origin data leak.

        Rejected in config so it can never reach the CORS middleware, whatever
        someone puts in an env var.
        """
        with pytest.raises(PydanticValidationError, match="allow-list"):
            _settings(cors_allowed_origins=["*"])

    def test_csv_environment_values_parse_into_lists(self) -> None:
        s = _settings(trusted_hosts="a.example, b.example ,c.example")
        assert s.trusted_hosts == ["a.example", "b.example", "c.example"]

    def test_api_key_is_not_exposed_by_repr(self) -> None:
        """SecretStr keeps the key out of tracebacks and debug output."""
        s = _settings()
        assert "euri-test-key-not-real" not in repr(s)
        assert "euri-test-key-not-real" not in str(s)
        assert s.euri_api_key.get_secret_value() == "euri-test-key-not-real"

    def test_budgets_reject_nonsense_values(self) -> None:
        with pytest.raises(PydanticValidationError):
            _settings(agent_max_tool_calls=0)
        with pytest.raises(PydanticValidationError):
            _settings(agent_wall_clock_seconds=-1)

    def test_configured_chat_models_deduplicates_but_keeps_order(self) -> None:
        s = _settings()
        models = s.configured_chat_models
        assert len(models) == len(set(models))
        assert s.euri_model_triage in models
        assert s.euri_model_supervisor in models

    def test_is_production_flag(self) -> None:
        assert _settings(environment="prod").is_production is True
        assert _settings(environment="dev").is_production is False


class TestModelValidation:
    @respx.mock
    async def test_passes_when_every_model_resolves(self) -> None:
        settings = _settings()
        wanted = [*settings.configured_chat_models, settings.euri_embedding_model]
        respx.get(f"{BASE}/models").mock(
            return_value=httpx.Response(200, json=_models_body(wanted))
        )
        client = EuriClient(settings)
        try:
            await validate_configured_models(client, settings)  # must not raise
        finally:
            await client.aclose()

    @respx.mock
    async def test_unknown_model_prevents_startup(self) -> None:
        """The Phase 1 exit criterion: a bad model ID stops the process."""
        settings = _settings(euri_model_supervisor="model-that-does-not-exist")
        respx.get(f"{BASE}/models").mock(
            return_value=httpx.Response(200, json=_models_body(["gpt-4.1-nano", "gpt-4.1-mini"]))
        )
        client = EuriClient(settings)
        try:
            with pytest.raises(ModelNotAvailableError, match="model-that-does-not-exist"):
                await validate_configured_models(client, settings)
        finally:
            await client.aclose()

    @respx.mock
    async def test_unreachable_gateway_prevents_startup(self) -> None:
        """Unable to verify is not the same as verified. Refuse to boot."""
        settings = _settings(euri_max_retries=0)
        respx.get(f"{BASE}/models").mock(return_value=httpx.Response(500, json={}))
        client = EuriClient(settings)
        try:
            with pytest.raises(ModelNotAvailableError, match="could not fetch"):
                await validate_configured_models(client, settings)
        finally:
            await client.aclose()

    async def test_known_unusable_model_is_rejected_without_a_network_call(self) -> None:
        """gemini-embedding-2-preview is 403 on our account and unmeterable.

        Blocked before any request, so a bad config is caught even offline.
        """
        settings = _settings(euri_embedding_model="gemini-embedding-2-preview")
        client = EuriClient(settings)
        try:
            with pytest.raises(ModelNotAvailableError, match="known-unusable"):
                await validate_configured_models(client, settings)
        finally:
            await client.aclose()
