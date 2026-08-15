"""Tenancy and identity: tenants, departments, users, and grants."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import Boolean, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.context import Role
from app.db.base import (
    Base,
    SoftDeleteMixin,
    TenantScopedMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    pg_enum,
)

if TYPE_CHECKING:
    from app.models.documents import Document


class Tenant(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """An organisation. The root isolation boundary."""

    __tablename__ = "tenants"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    #: Per-tenant UI brand colour, applied in light mode only — see
    #: docs/design-system.md §2.2 for why dark mode forces near-white.
    brand_color: Mapped[str | None] = mapped_column(String(7), default=None)

    #: Daily token ceiling. None means "use the platform default".
    daily_token_budget: Mapped[int | None] = mapped_column(default=None)

    departments: Mapped[list[Department]] = relationship(
        back_populates="tenant", cascade="all, delete-orphan"
    )
    users: Mapped[list[User]] = relationship(back_populates="tenant", cascade="all, delete-orphan")


class Department(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin):
    """HR, Finance, Legal, Operations… — the RBAC unit.

    Document access is granted per department, so this is the boundary that
    stops a Finance analyst reading HR compensation records.
    """

    __tablename__ = "departments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "slug", name="uq_departments_tenant_id_slug"),
        Index("ix_departments_tenant_id_name", "tenant_id", "name"),
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), default=None)

    tenant: Mapped[Tenant] = relationship(back_populates="departments")
    documents: Mapped[list[Document]] = relationship(back_populates="department")
    grants: Mapped[list[UserDepartment]] = relationship(
        back_populates="department", cascade="all, delete-orphan"
    )


class User(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin, SoftDeleteMixin):
    """Mirrors a Cognito user.

    `cognito_sub` is the join key to the identity provider. Role and grants are
    stored here and re-resolved on every request — the JWT authenticates, it
    does not authorise.
    """

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("cognito_sub", name="uq_users_cognito_sub"),
        UniqueConstraint("tenant_id", "email", name="uq_users_tenant_id_email"),
        Index("ix_users_tenant_id_role", "tenant_id", "role"),
    )

    cognito_sub: Mapped[str] = mapped_column(String(128), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(200), default=None)
    role: Mapped[Role] = mapped_column(
        pg_enum(Role, "role"),
        nullable=False,
        default=Role.USER,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    tenant: Mapped[Tenant] = relationship(back_populates="users")
    grants: Mapped[list[UserDepartment]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="selectin"
    )


class UserDepartment(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin):
    """A grant: this user may read this department's documents.

    Revoking a row here must immediately block retrieval *and* invalidate any
    cache entry keyed on the old grant set (FR-C3, FR-T7).
    """

    __tablename__ = "user_departments"
    __table_args__ = (
        UniqueConstraint("user_id", "department_id", name="uq_user_departments_user_id_dept"),
        Index("ix_user_departments_tenant_id_user_id", "tenant_id", "user_id"),
    )

    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    department_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=False
    )
    #: Department administrators can manage documents and grants within it.
    can_manage: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    user: Mapped[User] = relationship(back_populates="grants")
    department: Mapped[Department] = relationship(back_populates="grants")
