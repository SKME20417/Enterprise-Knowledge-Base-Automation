"""Application configuration.

One `Settings` object, loaded once at import, validated eagerly. A missing or
malformed required key must prevent the process from starting — a service that
boots with a broken config and fails at 3 a.m. is strictly worse than one that
refuses to boot at all.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# pydantic-settings JSON-decodes complex types from the environment *before*
# field validators run, so `FOO=a,b,c` fails to parse as a list. `NoDecode`
# turns that off and lets `_csv` below handle the comma-separated form the
# .env.example documents.
type CsvList = Annotated[list[str], NoDecode]

# .env lives at the repository root, one level above backend/.
_REPO_ROOT = Path(__file__).resolve().parents[3]


def _csv(value: str | list[str]) -> list[str]:
    """Accept either a real list or a comma-separated string from the environment."""
    if isinstance(value, list):
        return value
    return [item.strip() for item in value.split(",") if item.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(_REPO_ROOT / ".env", _REPO_ROOT / ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---------------------------------------------------------------- app ---
    environment: Literal["dev", "prod"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    api_base_url: str = "http://localhost:8000"
    cors_allowed_origins: CsvList = Field(default_factory=lambda: ["http://localhost:5173"])
    trusted_hosts: CsvList = Field(default_factory=lambda: ["localhost", "127.0.0.1"])

    # ------------------------------------------------------- euri gateway ---
    # The only genuinely required secret in Phase 1. No default: absence is fatal.
    euri_api_key: SecretStr
    euri_base_url: str = "https://api.euron.one/api/v1/euri"
    euri_timeout_seconds: float = Field(default=60.0, gt=0)
    euri_max_retries: int = Field(default=3, ge=0, le=10)

    euri_model_triage: str = "gpt-4.1-nano"
    euri_model_verifier: str = "gpt-4.1-nano"
    euri_model_fast: str = "gpt-4.1-mini"
    euri_model_specialist: str = "gpt-4.1-mini"
    euri_model_supervisor: str = "gpt-4.1"
    euri_model_synthesis: str = "gpt-4.1"
    euri_model_guard: str = "llama-guard-4-12b"
    euri_fallback_chain: CsvList = Field(
        default_factory=lambda: ["gpt-4.1-mini", "llama-3.3-70b-versatile", "openai/gpt-oss-20b"]
    )

    euri_embedding_model: str = "text-embedding-3-small"
    euri_embedding_dimensions: int = Field(default=1536, ge=64, le=4096)

    # Verify every configured model resolves against GET /models at startup.
    # Disable only for offline development.
    validate_models_on_startup: bool = True

    # ----------------------------------------------------- agent budgets ---
    # Enforced by counters in the graph, never by prompt text.
    agent_max_tool_calls: int = Field(default=12, ge=1, le=100)
    agent_max_iterations: int = Field(default=6, ge=1, le=50)
    agent_max_verify_retries: int = Field(default=2, ge=0, le=10)
    agent_wall_clock_seconds: float = Field(default=45.0, gt=0)
    agent_context_token_budget: int = Field(default=24_000, ge=1_000)
    agent_max_output_tokens: int = Field(default=1_500, ge=1)
    agent_recursion_limit: int = Field(default=30, ge=1)

    # ------------------------------------------------ data stores (P2+) ---
    database_url: str = "postgresql+asyncpg://ekba:ekba@localhost:5432/ekba"
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_collection: str = "ekba_chunks_dev"
    redis_url: str = "redis://localhost:6379/0"
    cache_ttl_seconds: int = Field(default=86_400, ge=0)
    cache_similarity_threshold: float = Field(default=0.97, ge=0.0, le=1.0)

    # ------------------------------------------------------ rate limits ---
    rate_limit_chat: int = Field(default=20, ge=1)
    rate_limit_search: int = Field(default=40, ge=1)
    rate_limit_upload: int = Field(default=5, ge=1)

    # -------------------------------------------------------------- aws ---
    aws_region: str = "ap-south-1"
    s3_bucket_documents: str = "ekba-dev-documents"
    s3_presigned_url_ttl_seconds: int = Field(default=900, ge=60, le=3600)

    # ---------------------------------------------------------- cognito ---
    cognito_user_pool_id: str | None = None
    cognito_client_id: str | None = None
    cognito_region: str | None = None
    #: Clock skew tolerance on exp/nbf. Deliberately small: a generous window
    #: extends the life of a revoked token by exactly that much.
    jwt_leeway_seconds: int = Field(default=10, ge=0, le=60)
    #: How long a fetched JWKS stays trusted before a background refresh.
    jwks_cache_seconds: int = Field(default=3600, ge=60)
    #: Floor between JWKS refetches triggered by an unknown `kid`. Without it,
    #: a stream of tokens carrying random kids becomes an amplification attack
    #: against the Cognito JWKS endpoint.
    jwks_min_refetch_seconds: int = Field(default=60, ge=5)

    # ------------------------------------------------------ langsmith ---
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "ekba-dev"
    langsmith_tracing: bool = False

    # -------------------------------------------------------- validators ---
    _split = field_validator(
        "cors_allowed_origins", "trusted_hosts", "euri_fallback_chain", mode="before"
    )(_csv)

    @field_validator("cors_allowed_origins")
    @classmethod
    def _no_wildcard_origin(cls, v: list[str]) -> list[str]:
        # A wildcard origin with credentials is a cross-origin data leak.
        # Rejected here so it can never reach the CORS middleware.
        if "*" in v:
            raise ValueError("cors_allowed_origins must be an explicit allow-list, never '*'")
        return v

    @property
    def is_production(self) -> bool:
        return self.environment == "prod"

    @property
    def cognito_issuer(self) -> str | None:
        """Expected `iss` claim. Compared exactly — never by prefix."""
        if not (self.cognito_region and self.cognito_user_pool_id):
            return None
        return (
            f"https://cognito-idp.{self.cognito_region}.amazonaws.com/{self.cognito_user_pool_id}"
        )

    @property
    def cognito_jwks_uri(self) -> str | None:
        issuer = self.cognito_issuer
        return f"{issuer}/.well-known/jwks.json" if issuer else None

    @property
    def auth_configured(self) -> bool:
        return bool(self.cognito_issuer and self.cognito_client_id)

    @property
    def configured_chat_models(self) -> list[str]:
        """Every chat model this process may call — used for startup validation."""
        seen = dict.fromkeys(
            [
                self.euri_model_triage,
                self.euri_model_verifier,
                self.euri_model_fast,
                self.euri_model_specialist,
                self.euri_model_supervisor,
                self.euri_model_synthesis,
                self.euri_model_guard,
                *self.euri_fallback_chain,
            ]
        )
        return list(seen)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached accessor. Import this, never construct `Settings()` directly."""
    return Settings()  # values come from env / .env


SettingsDep = Annotated[Settings, "FastAPI dependency alias"]
