"""Append-only security audit log.

No UPDATE or DELETE grants exist on this table (see the initial migration).
An audit log that can be edited is not an audit log.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TenantScopedMixin, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum
from app.models.enums import AuditAction, AuditSeverity


class AuditEvent(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_tenant_id_created_at", "tenant_id", "created_at"),
        Index("ix_audit_events_correlation_id", "correlation_id"),
        Index("ix_audit_events_action_severity", "action", "severity"),
    )

    #: Nullable: failed logins and rejected tokens have no resolved user.
    user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), default=None
    )

    action: Mapped[AuditAction] = mapped_column(
        pg_enum(AuditAction, "audit_action"),
        nullable=False,
    )
    severity: Mapped[AuditSeverity] = mapped_column(
        pg_enum(AuditSeverity, "audit_severity"),
        nullable=False,
        default=AuditSeverity.INFO,
    )

    resource_type: Mapped[str | None] = mapped_column(String(60), default=None)
    resource_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), default=None)

    source_ip: Mapped[str | None] = mapped_column(INET, default=None)
    user_agent: Mapped[str | None] = mapped_column(String(500), default=None)

    #: Structured context. Must never contain credentials, tokens, or document
    #: content — the redaction processor applies to logs, not to this column,
    #: so callers are responsible for what they put here.
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
