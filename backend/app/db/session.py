"""Async engine, session factory, and the RLS transaction guard."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.sql import text

from app.core.config import Settings
from app.core.context import TenantContext
from app.core.logging import get_logger

logger = get_logger(__name__)

#: Postgres GUC read by the row-level security policies.
RLS_TENANT_SETTING = "app.tenant_id"

#: Non-owner role the application runs as. Table owners and superusers bypass
#: RLS entirely, so policies only bite once we switch to this role.
APP_ROLE = "ekba_app"


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url,
        echo=False,
        pool_pre_ping=True,  # a recycled-but-dead connection fails on checkout, not mid-query
        pool_size=10,
        max_overflow=10,
        pool_recycle=1800,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,  # objects stay usable after commit in a response
        autoflush=False,
    )


async def apply_rls_context(session: AsyncSession, ctx: TenantContext) -> None:
    """Bind the tenant to this transaction and drop to the RLS-bound role.

    Both statements are transaction-scoped:

    * `SET LOCAL ROLE` — without it the app runs as the table owner, which
      **bypasses RLS**, making every policy decorative.
    * `set_config(..., true)` — the third argument is `is_local`. A non-local
      `SET` would persist on the pooled connection and leak one tenant's scope
      into the next request that borrows it.

    Getting either wrong turns row-level security into decoration, which is
    worse than not having it: it invites people to trust it.
    """
    await session.execute(text(f"SET LOCAL ROLE {APP_ROLE}"))
    await session.execute(
        text(f"SELECT set_config('{RLS_TENANT_SETTING}', :tenant_id, true)"),
        {"tenant_id": str(ctx.tenant_id)},
    )


@asynccontextmanager
async def tenant_session(
    factory: async_sessionmaker[AsyncSession], ctx: TenantContext
) -> AsyncIterator[AsyncSession]:
    """A session with RLS bound and a transaction already open.

    Prefer this over a bare session anywhere a tenant is known: it makes the
    database enforce isolation even if application-level filtering is missed.
    """
    async with factory() as session, session.begin():
        await apply_rls_context(session, ctx)
        yield session


@asynccontextmanager
async def system_session(
    factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """A session with no tenant bound.

    Only for genuinely cross-tenant work: migrations, seeding, reconciliation
    jobs, and resolving a user's tenant during authentication — the one lookup
    that necessarily happens before a tenant is known.
    """
    async with factory() as session:
        yield session
