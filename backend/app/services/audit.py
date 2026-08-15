"""Audit event recording.

Append-only by database grant (see the RLS migration). This module is the
sanctioned way to write one.

Auth events are the interesting case: a failed login has no resolved user and
often no resolved tenant, so it cannot go through the tenant-scoped repository.
Those are written with a system session and an explicit tenant, or dropped to
logs when no tenant can be determined at all.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import TenantContext
from app.core.logging import get_logger
from app.models.audit import AuditEvent
from app.models.enums import AuditAction, AuditSeverity

logger = get_logger(__name__)

#: Actions that always warrant a CRITICAL record — someone is probing.
_CRITICAL_ACTIONS = frozenset(
    {
        AuditAction.CROSS_TENANT_ATTEMPT,
        AuditAction.TOOL_DENIED,
    }
)


def _severity_for(action: AuditAction, explicit: AuditSeverity | None) -> AuditSeverity:
    if explicit is not None:
        return explicit
    if action in _CRITICAL_ACTIONS:
        return AuditSeverity.CRITICAL
    if action in {AuditAction.LOGIN_FAILURE, AuditAction.TOKEN_REJECTED}:
        return AuditSeverity.WARNING
    return AuditSeverity.INFO


async def record_event(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    action: AuditAction,
    correlation_id: str,
    user_id: UUID | None = None,
    severity: AuditSeverity | None = None,
    resource_type: str | None = None,
    resource_id: UUID | None = None,
    source_ip: str | None = None,
    user_agent: str | None = None,
    detail: dict[str, Any] | None = None,
) -> AuditEvent:
    """Write one audit row.

    `detail` must never contain credentials, tokens, or document content. The
    log redaction processor does not apply to database columns — whatever is
    passed here is stored verbatim.
    """
    event = AuditEvent(
        tenant_id=tenant_id,
        user_id=user_id,
        action=action,
        severity=_severity_for(action, severity),
        resource_type=resource_type,
        resource_id=resource_id,
        source_ip=source_ip,
        user_agent=(user_agent or "")[:500] or None,
        detail=detail or {},
        correlation_id=correlation_id,
    )
    session.add(event)
    await session.flush()
    return event


async def record_for_context(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    action: AuditAction,
    **kwargs: Any,
) -> AuditEvent:
    """Convenience wrapper when a `TenantContext` is already established."""
    return await record_event(
        session,
        tenant_id=ctx.tenant_id,
        user_id=ctx.user_id,
        correlation_id=ctx.correlation_id,
        action=action,
        **kwargs,
    )


def log_unattributable_auth_failure(
    *, action: AuditAction, correlation_id: str, reason: str, source_ip: str | None
) -> None:
    """An auth failure with no resolvable tenant.

    A rejected token cannot be attributed to a tenant — its claims are, by
    definition, untrusted. Writing it under a guessed tenant_id would let an
    attacker forge rows into someone else's audit log, so it goes to the
    application log instead, where the alarm on auth-failure rate reads it.
    """
    logger.warning(
        "auth_failure",
        action=action.value,
        correlation_id=correlation_id,
        reason=reason,
        source_ip=source_ip,
    )
