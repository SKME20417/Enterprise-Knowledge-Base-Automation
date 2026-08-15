"""Declarative base, naming conventions, and shared column mixins."""

from __future__ import annotations

from datetime import datetime
from enum import Enum as PyEnum
from typing import Any, ClassVar
from uuid import UUID

from sqlalchemy import DateTime, Enum, ForeignKey, MetaData, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.context import uuid7

# Deterministic constraint names. Without these, Alembic autogenerate produces
# database-assigned names that differ between environments, and a migration
# that tries to drop a constraint by name fails on exactly one of them.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def pg_enum[E: PyEnum](enum_cls: type[E], name: str) -> Enum:
    """A native Postgres enum whose labels are the enum **values**.

    SQLAlchemy defaults to storing member *names*, so `Role.ADMIN` would land
    in the database as `ADMIN` while every API payload, log line, and Cognito
    group says `admin`. That mismatch stays invisible through the ORM (which
    converts both ways) and only surfaces in raw SQL, analytics queries, and
    anything reading the database directly.
    """
    return Enum(
        enum_cls,
        name=name,
        native_enum=True,
        validate_strings=True,
        values_callable=lambda members: [m.value for m in members],
    )


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    type_annotation_map: ClassVar[dict[Any, Any]] = {
        dict[str, Any]: JSONB,
        list[str]: JSONB,
    }

    def __repr__(self) -> str:
        pk = getattr(self, "id", None)
        return f"<{type(self).__name__} id={pk}>"


class UUIDPrimaryKeyMixin:
    """UUIDv7 primary key — time-sortable, not enumerable."""

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid7)


class TimestampMixin:
    """UTC timestamps. Never naive — a naive timestamp is a bug waiting for a
    daylight-saving boundary."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class TenantScopedMixin:
    """Every row belongs to exactly one tenant.

    A table without this cannot be safely queried by the tenant-scoped
    repository base, which is the point: the type system should make an
    unscoped table obvious.
    """

    @property
    def __tenant_fk__(self) -> str:  # pragma: no cover - documentation only
        return "tenants.id"

    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


class SoftDeleteMixin:
    """Soft delete for rows that must survive their own removal for audit.

    Note this is *not* how documents are purged: FR-I16 requires a real cascade
    across S3, Qdrant, and Postgres, because a "deleted" document whose vectors
    remain is still answerable.
    """

    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None
