"""Tenant-scoped repository base.

The security property this file exists to provide: **it is not possible to
build a query here without a tenant filter.** Not "discouraged" — impossible,
because the only query constructor applies the filter and the session is never
handed out.

Discipline fails under deadline pressure; constructors don't.
"""

from __future__ import annotations

from typing import Any, ClassVar, Protocol, Self
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import TenantContext
from app.core.exceptions import AuthorizationError
from app.core.logging import get_logger

logger = get_logger(__name__)


class TenantScopedModel(Protocol):
    """Structural type for a model carrying a tenant boundary."""

    id: Any
    tenant_id: Any


class TenantScopedRepository[ModelT: TenantScopedModel]:
    """Base for every repository over a tenant-scoped table."""

    #: Subclasses must set this.
    model: ClassVar[Any]

    def __init__(self, session: AsyncSession, ctx: TenantContext) -> None:
        if self.model is None:  # pragma: no cover - programming error
            raise TypeError(f"{type(self).__name__} must set `model`")
        # ctx is required positionally: there is no way to construct an
        # unscoped repository, which is the point.
        self._session = session
        self._ctx = ctx

    @property
    def ctx(self) -> TenantContext:
        return self._ctx

    # -- query construction --------------------------------------------------
    def _scoped(self) -> Select[tuple[ModelT]]:
        """The only sanctioned way to start a query.

        Every read in every subclass goes through here, so the tenant predicate
        cannot be forgotten at a call site.
        """
        return select(self.model).where(self.model.tenant_id == self._ctx.tenant_id)

    # -- reads ---------------------------------------------------------------
    async def get(self, entity_id: UUID) -> ModelT | None:
        """Fetch by ID within the caller's tenant.

        Returns None for a row in another tenant — indistinguishable from "does
        not exist", which is deliberate: the API renders both as 404 so an
        attacker cannot probe for the existence of other tenants' records.
        """
        result = await self._session.execute(self._scoped().where(self.model.id == entity_id))
        return result.scalar_one_or_none()

    async def get_or_raise(self, entity_id: UUID) -> ModelT:
        entity = await self.get(entity_id)
        if entity is None:
            raise AuthorizationError(
                "resource not found in tenant scope",
                model=self.model.__name__,
                entity_id=str(entity_id),
                tenant_id=str(self._ctx.tenant_id),
            )
        return entity

    async def list(self, *, limit: int = 50, offset: int = 0) -> list[ModelT]:
        # Bounded by default: an unbounded list endpoint is a denial-of-service
        # waiting for a tenant with a large corpus.
        limit = max(1, min(limit, 200))
        result = await self._session.execute(
            self._scoped().order_by(self.model.id.desc()).limit(limit).offset(offset)
        )
        return list(result.scalars().all())

    async def count(self) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(self.model)
            .where(self.model.tenant_id == self._ctx.tenant_id)
        )
        return int(result.scalar_one())

    async def exists(self, entity_id: UUID) -> bool:
        return await self.get(entity_id) is not None

    # -- writes --------------------------------------------------------------
    async def add(self, entity: ModelT) -> ModelT:
        """Persist, forcing the tenant to the caller's own.

        Any `tenant_id` already set on the object is overwritten rather than
        trusted. Callers do not get to choose which tenant they write into,
        even by accident.
        """
        supplied = getattr(entity, "tenant_id", None)
        if supplied is not None and supplied != self._ctx.tenant_id:
            logger.warning(
                "tenant_id_overridden_on_insert",
                model=type(entity).__name__,
                supplied=str(supplied),
                enforced=str(self._ctx.tenant_id),
            )
        entity.tenant_id = self._ctx.tenant_id
        self._session.add(entity)
        await self._session.flush()
        return entity

    async def delete(self, entity_id: UUID) -> None:
        """Delete within tenant scope. Missing or foreign rows raise."""
        entity = await self.get_or_raise(entity_id)
        await self._session.delete(entity)
        await self._session.flush()

    # -- construction helper -------------------------------------------------
    @classmethod
    def for_context(cls, session: AsyncSession, ctx: TenantContext) -> Self:
        return cls(session, ctx)
