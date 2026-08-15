"""Migrations must apply and roll back cleanly, and the seed must be idempotent.

A migration without a working `downgrade()` is a one-way door: the first time a
release has to be reverted, the database cannot come with it.
"""

from __future__ import annotations

import asyncio

import asyncpg
import pytest
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from alembic import command
from app.core.context import Role
from app.db.session import system_session
from app.models import TENANT_SCOPED_TABLES
from tests.conftest import PG_CREDS, PG_HOSTPORT

ROUNDTRIP_DB = "ekba_migration_roundtrip"
ADMIN_DSN = f"postgresql://{PG_CREDS}@{PG_HOSTPORT}/postgres"
ROUNDTRIP_DSN = f"postgresql://{PG_CREDS}@{PG_HOSTPORT}/{ROUNDTRIP_DB}"
ROUNDTRIP_URL = f"postgresql+asyncpg://{PG_CREDS}@{PG_HOSTPORT}/{ROUNDTRIP_DB}"


def _run(coro):  # type: ignore[no-untyped-def]
    """Run a coroutine in a loop we own and fully tear down.

    These tests are synchronous because `alembic.command.upgrade` calls
    `asyncio.run` internally (via env.py), which cannot happen inside an
    already-running loop. `asyncio.run` here would leave a loop for the garbage
    collector to finalise, which surfaces as an unraisable-exception warning —
    and the suite is configured to treat warnings as errors.
    """
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()
        asyncio.set_event_loop(None)


async def _table_names(dsn: str) -> set[str]:
    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        return {r["tablename"] for r in rows}
    finally:
        await conn.close()


@pytest.fixture
def roundtrip_config() -> Config:
    async def _recreate() -> None:
        conn = await asyncpg.connect(ADMIN_DSN)
        try:
            await conn.execute(
                f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                f"WHERE datname = '{ROUNDTRIP_DB}' AND pid <> pg_backend_pid()"
            )
            await conn.execute(f'DROP DATABASE IF EXISTS "{ROUNDTRIP_DB}"')
            await conn.execute(f'CREATE DATABASE "{ROUNDTRIP_DB}"')
        finally:
            await conn.close()

    _run(_recreate())
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", ROUNDTRIP_URL)
    return config


class TestMigrationRoundTrip:
    def test_upgrade_then_downgrade_to_base_leaves_no_tables(
        self, roundtrip_config: Config
    ) -> None:
        """Full round trip, run for real against Postgres."""
        command.upgrade(roundtrip_config, "head")

        after_upgrade = _run(_table_names(ROUNDTRIP_DSN))
        assert "documents" in after_upgrade
        assert "tool_invocations" in after_upgrade
        assert len(after_upgrade) >= 16

        command.downgrade(roundtrip_config, "base")

        after_downgrade = _run(_table_names(ROUNDTRIP_DSN))
        # alembic_version survives by design; nothing of ours should.
        assert after_downgrade <= {"alembic_version"}, f"left behind: {after_downgrade}"

    def test_upgrade_is_repeatable_after_downgrade(self, roundtrip_config: Config) -> None:
        """Down then up again must work.

        This is what catches a downgrade that drops a table but leaves its enum
        type behind — the re-upgrade then fails with "type already exists".
        """
        command.upgrade(roundtrip_config, "head")
        command.downgrade(roundtrip_config, "base")
        command.upgrade(roundtrip_config, "head")  # must not raise


class TestSchemaInvariants:
    async def test_every_tenant_scoped_table_has_a_tenant_id_index(
        self, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        """A tenant filter on every query is only affordable if it is indexed.

        An unindexed filter is a filter someone eventually proposes removing
        because it is slow.
        """
        async with system_session(session_factory) as session:
            rows = (
                await session.execute(
                    text("SELECT tablename, indexdef FROM pg_indexes WHERE schemaname = 'public'")
                )
            ).all()

        by_table: dict[str, list[str]] = {}
        for table, indexdef in rows:
            by_table.setdefault(table, []).append(indexdef)

        missing = [
            table
            for table in TENANT_SCOPED_TABLES
            if not any("tenant_id" in d for d in by_table.get(table, []))
        ]
        assert missing == [], f"no tenant_id index on: {missing}"

    async def test_money_column_is_numeric_not_float(
        self, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        """Float accumulation drifts, and it drifts in whichever direction is
        hardest to explain on an invoice."""
        async with system_session(session_factory) as session:
            data_type = (
                await session.execute(
                    text(
                        "SELECT data_type FROM information_schema.columns "
                        "WHERE table_name = 'request_usage' AND column_name = 'estimated_cost'"
                    )
                )
            ).scalar_one()
        assert data_type == "numeric"

    async def test_timestamps_are_timezone_aware(
        self, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        async with system_session(session_factory) as session:
            naive = (
                (
                    await session.execute(
                        text(
                            "SELECT table_name || '.' || column_name "
                            "FROM information_schema.columns "
                            "WHERE table_schema = 'public' "
                            "AND data_type = 'timestamp without time zone'"
                        )
                    )
                )
                .scalars()
                .all()
            )
        assert list(naive) == [], f"naive timestamp columns: {list(naive)}"


class TestSeed:
    async def test_seed_is_idempotent(
        self, session_factory: async_sessionmaker[AsyncSession], settings
    ) -> None:
        """Safe to run on every container start, so it can live in an entrypoint."""
        from app.db.seed import seed_database
        from app.models.tenancy import Department, Tenant, User

        await seed_database(settings)
        await seed_database(settings)  # second run must be a no-op

        async with system_session(session_factory) as session:
            tenants = (
                await session.execute(text("SELECT count(*) FROM tenants WHERE slug = 'acme'"))
            ).scalar_one()
            tenant_id = (
                await session.execute(text("SELECT id FROM tenants WHERE slug = 'acme'"))
            ).scalar_one()
            departments = (
                await session.execute(
                    text("SELECT count(*) FROM departments WHERE tenant_id = :t"),
                    {"t": tenant_id},
                )
            ).scalar_one()
            users = (
                await session.execute(
                    text("SELECT count(*) FROM users WHERE tenant_id = :t"), {"t": tenant_id}
                )
            ).scalar_one()

        assert tenants == 1
        assert departments == 4
        assert users == 4
        assert Tenant is not None and Department is not None and User is not None

    async def test_seeded_roles_cover_every_level(
        self, session_factory: async_sessionmaker[AsyncSession], settings
    ) -> None:
        """Every role must exist locally, or role-specific bugs go unnoticed
        until someone hits them in a deployed environment."""
        from app.db.seed import seed_database

        await seed_database(settings)
        async with system_session(session_factory) as session:
            roles = (
                (
                    await session.execute(
                        text(
                            "SELECT DISTINCT u.role::text FROM users u "
                            "JOIN tenants t ON t.id = u.tenant_id WHERE t.slug = 'acme'"
                        )
                    )
                )
                .scalars()
                .all()
            )

        assert {Role.ADMIN.value, Role.DEPT_ADMIN.value, Role.USER.value} <= set(roles)
