"""Repositories for tenants, departments, users, and grants."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.context import DepartmentId, Role, TenantContext, TenantId, UserId
from app.models.tenancy import Department, Tenant, User, UserDepartment
from app.repositories.base import TenantScopedRepository


class DepartmentRepository(TenantScopedRepository[Department]):
    model = Department

    async def get_by_slug(self, slug: str) -> Department | None:
        result = await self._session.execute(self._scoped().where(Department.slug == slug))
        return result.scalar_one_or_none()

    async def all_ids(self) -> frozenset[DepartmentId]:
        result = await self._session.execute(
            select(Department.id).where(Department.tenant_id == self._ctx.tenant_id)
        )
        return frozenset(DepartmentId(row) for row in result.scalars().all())


class UserRepository(TenantScopedRepository[User]):
    model = User

    async def get_by_email(self, email: str) -> User | None:
        result = await self._session.execute(
            self._scoped().where(User.email == email.lower(), User.deleted_at.is_(None))
        )
        return result.scalar_one_or_none()


class GrantRepository(TenantScopedRepository[UserDepartment]):
    model = UserDepartment

    async def for_user(self, user_id: UUID) -> list[UserDepartment]:
        result = await self._session.execute(
            self._scoped().where(UserDepartment.user_id == user_id)
        )
        return list(result.scalars().all())

    async def revoke(self, user_id: UUID, department_id: UUID) -> bool:
        """Remove a grant. Returns False if it did not exist.

        Callers must invalidate cache entries for this user afterwards
        (FR-C3): a revoked grant that still has a warm cache entry is an
        access-control bypass with a TTL on it.
        """
        result = await self._session.execute(
            self._scoped().where(
                UserDepartment.user_id == user_id,
                UserDepartment.department_id == department_id,
            )
        )
        grant = result.scalar_one_or_none()
        if grant is None:
            return False
        await self._session.delete(grant)
        await self._session.flush()
        return True


class TenantDirectory:
    """Cross-tenant lookups that necessarily happen *before* a tenant is known.

    Deliberately not a `TenantScopedRepository`: resolving which tenant a
    Cognito subject belongs to is the one query that cannot be tenant-scoped,
    because the tenant is its output. Everything downstream of it is scoped.

    Use only from a system session, only during authentication and
    provisioning.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_tenant(self, tenant_id: UUID) -> Tenant | None:
        result = await self._session.execute(select(Tenant).where(Tenant.id == tenant_id))
        return result.scalar_one_or_none()

    async def get_tenant_by_slug(self, slug: str) -> Tenant | None:
        result = await self._session.execute(select(Tenant).where(Tenant.slug == slug))
        return result.scalar_one_or_none()

    async def resolve_user(self, cognito_sub: str) -> User | None:
        """Find an active user by their identity-provider subject."""
        result = await self._session.execute(
            select(User)
            .options(selectinload(User.grants))
            .where(
                User.cognito_sub == cognito_sub,
                User.is_active.is_(True),
                User.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def build_context(self, cognito_sub: str, correlation_id: str) -> TenantContext | None:
        """Assemble the authorisation context from the database.

        Grants are read live rather than taken from JWT claims: a token minted
        before a permission was revoked must not still carry that permission.
        """
        user = await self.resolve_user(cognito_sub)
        if user is None:
            return None
        return TenantContext(
            tenant_id=TenantId(user.tenant_id),
            user_id=UserId(user.id),
            role=Role(user.role),
            department_ids=frozenset(DepartmentId(g.department_id) for g in user.grants),
            correlation_id=correlation_id,
        )
