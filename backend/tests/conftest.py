"""Shared test fixtures.

Gateway calls are faked with `respx` so the suite is deterministic and offline.
The **database is real Postgres**, because the properties under test —
row-level security, native enums, transaction-scoped settings — do not exist on
SQLite. A green RLS test on SQLite would be a lie.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator

import asyncpg
import pytest
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from alembic import command
from app.core.config import Settings, get_settings
from app.core.context import DepartmentId, Role, TenantContext, TenantId, UserId, uuid7

TEST_DB = "ekba_test"

# Locally, docker-compose publishes Postgres on 5433 to avoid colliding with a
# native install. CI has no such conflict and uses 5432, so the host:port is
# configurable rather than baked in.
PG_HOSTPORT = os.environ.get("TEST_PG_HOSTPORT", "localhost:5433")
PG_CREDS = os.environ.get("TEST_PG_CREDS", "ekba:ekba")

ADMIN_DSN = f"postgresql://{PG_CREDS}@{PG_HOSTPORT}/postgres"
TEST_DSN = f"postgresql://{PG_CREDS}@{PG_HOSTPORT}/{TEST_DB}"
TEST_SQLALCHEMY_URL = f"postgresql+asyncpg://{PG_CREDS}@{PG_HOSTPORT}/{TEST_DB}"

TEST_ENV = {
    "EURI_API_KEY": "euri-test-key-not-real",
    "EURI_BASE_URL": "https://gateway.test/api/v1/euri",
    "ENVIRONMENT": "dev",
    "LOG_LEVEL": "WARNING",
    "VALIDATE_MODELS_ON_STARTUP": "false",
    # Starlette's test client sends Host: testserver.
    "TRUSTED_HOSTS": "testserver,localhost,127.0.0.1",
    "CORS_ALLOWED_ORIGINS": "http://localhost:5173",
    "DATABASE_URL": TEST_SQLALCHEMY_URL,
    # Cognito is never contacted: the JWKS endpoint is faked with respx and
    # tokens are signed with a locally generated key.
    "COGNITO_REGION": "ap-south-1",
    "COGNITO_USER_POOL_ID": "ap-south-1_testpool",
    "COGNITO_CLIENT_ID": "test-client-id",
    "JWKS_MIN_REFETCH_SECONDS": "5",
}

COGNITO_ISSUER = "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_testpool"
COGNITO_JWKS_URI = f"{COGNITO_ISSUER}/.well-known/jwks.json"
COGNITO_CLIENT_ID = "test-client-id"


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
async def client(settings: Settings, _migrated_database: str) -> AsyncIterator[AsyncClient]:
    """An HTTP client bound to the real ASGI app, exercising all middleware.

    Depends on the migrated database because the app's lifespan builds a
    session factory and `/health/ready` genuinely queries it.
    """
    from app.main import create_app

    app = create_app(settings)
    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as http_client,
        app.router.lifespan_context(app),
    ):
        yield http_client


# ---------------------------------------------------------------- database ---
@pytest.fixture(scope="session")
def _migrated_database() -> Iterator[str]:
    """Create a throwaway database, migrate it, and drop it afterwards.

    Session-scoped: migrations are slow and the schema is immutable during a
    run. Tests isolate by using distinct tenants, not distinct databases.
    """
    import asyncio

    async def _recreate() -> None:
        conn = await asyncpg.connect(ADMIN_DSN)
        try:
            await conn.execute(
                f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                f"WHERE datname = '{TEST_DB}' AND pid <> pg_backend_pid()"
            )
            await conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}"')
            await conn.execute(f'CREATE DATABASE "{TEST_DB}"')
        finally:
            await conn.close()

    asyncio.run(_recreate())

    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = TEST_SQLALCHEMY_URL
    get_settings.cache_clear()

    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", TEST_SQLALCHEMY_URL)
    command.upgrade(config, "head")

    yield TEST_SQLALCHEMY_URL

    get_settings.cache_clear()
    if previous is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = previous


@pytest.fixture
async def engine(_migrated_database: str) -> AsyncIterator[AsyncEngine]:
    from app.db.session import create_engine

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    eng = create_engine(settings)
    yield eng
    await eng.dispose()


@pytest.fixture
def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    from app.db.session import create_session_factory

    return create_session_factory(engine)


@pytest.fixture
async def seeded(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[dict[str, object]]:
    """Two tenants with departments and users.

    Two, deliberately: a single-tenant fixture cannot catch a cross-tenant
    leak, which is the failure mode these tests exist to find.
    """
    from app.db.session import system_session
    from app.models.tenancy import Department, Tenant, User, UserDepartment

    data: dict[str, object] = {}

    async with system_session(session_factory) as session, session.begin():
        built: dict[str, dict[str, object]] = {}
        # Suffix from the *tail* of the UUID: uuid7 puts the millisecond
        # timestamp in the leading bytes, so `hex[:8]` is identical for
        # anything created in the same millisecond — which is most of a
        # test run.
        for key, slug in (
            ("a", f"acme-{uuid7().hex[-12:]}"),
            ("b", f"globex-{uuid7().hex[-12:]}"),
        ):
            tenant = Tenant(name=slug.title(), slug=slug)
            session.add(tenant)
            await session.flush()

            hr = Department(tenant_id=tenant.id, slug="hr", name="Human Resources")
            fin = Department(tenant_id=tenant.id, slug="finance", name="Finance")
            session.add_all([hr, fin])
            await session.flush()

            admin = User(
                tenant_id=tenant.id,
                email=f"admin@{slug}.test",
                role=Role.ADMIN,
                cognito_sub=f"sub-admin-{slug}",
            )
            member = User(
                tenant_id=tenant.id,
                email=f"user@{slug}.test",
                role=Role.USER,
                cognito_sub=f"sub-user-{slug}",
            )
            session.add_all([admin, member])
            await session.flush()

            # `member` can read HR only — Finance is deliberately withheld
            # so department-level denial is testable.
            session.add(UserDepartment(tenant_id=tenant.id, user_id=member.id, department_id=hr.id))
            await session.flush()

            built[key] = {
                "tenant": tenant,
                "tenant_id": TenantId(tenant.id),
                "hr": DepartmentId(hr.id),
                "finance": DepartmentId(fin.id),
                "admin_id": UserId(admin.id),
                "member_id": UserId(member.id),
            }
        data = built  # type: ignore[assignment]

    yield data


def make_ctx(
    tenant_id: TenantId,
    user_id: UserId,
    *,
    role: Role = Role.USER,
    departments: frozenset[DepartmentId] = frozenset(),
) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        user_id=user_id,
        role=role,
        department_ids=departments,
        correlation_id=str(uuid7()),
    )
