"""FastAPI dependencies: authentication, authorisation, and sessions.

This is the seam where a verified token becomes an authorisation decision.
The rule it enforces: **the JWT authenticates, the database authorises.**
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import DepartmentId, Role, TenantContext
from app.core.correlation import get_correlation_id
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.jwt import TokenVerifier, VerifiedToken
from app.core.logging import get_logger
from app.db.session import system_session, tenant_session
from app.models.enums import AuditAction
from app.repositories.tenancy import TenantDirectory
from app.services.audit import log_unattributable_auth_failure

logger = get_logger(__name__)

# auto_error=False so a missing header produces our own audited 401 rather than
# Starlette's bare 403, which is both the wrong code and unlogged.
_bearer = HTTPBearer(auto_error=False)

#: Cognito group -> role. Provisioning flows through groups; the database row
#: remains authoritative (see `_resolve_role`).
GROUP_TO_ROLE = {
    "ekba-admin": Role.ADMIN,
    "ekba-dept-admin": Role.DEPT_ADMIN,
    "ekba-user": Role.USER,
}


def _client_ip(request: Request) -> str | None:
    # Behind an ALB the real address is the first XFF entry. Trusted only
    # because nothing but the load balancer can reach the app subnet.
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


async def get_verified_token(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> VerifiedToken:
    """Verify the bearer token, or raise a generic 401.

    Failures are logged with a specific reason and returned generically:
    telling a caller *which* check failed is free tuning for an attacker.
    """
    correlation_id = get_correlation_id() or "unknown"
    source_ip = _client_ip(request)

    if credentials is None or not credentials.credentials:
        log_unattributable_auth_failure(
            action=AuditAction.TOKEN_REJECTED,
            correlation_id=correlation_id,
            reason="missing bearer token",
            source_ip=source_ip,
        )
        raise AuthenticationError("missing bearer token")

    verifier: TokenVerifier = request.app.state.token_verifier
    try:
        return await verifier.verify(credentials.credentials)
    except AuthenticationError as exc:
        log_unattributable_auth_failure(
            action=AuditAction.TOKEN_REJECTED,
            correlation_id=correlation_id,
            reason=exc.message,
            source_ip=source_ip,
        )
        raise


def _resolve_role(db_role: Role, groups: tuple[str, ...]) -> Role:
    """The database row wins.

    Cognito groups are how a role is *provisioned*; the `users` row is what the
    system enforces. If they disagree, that is drift worth investigating — and
    the safe reading is the stored one, because a token issued before a
    demotion still carries the old group.
    """
    group_roles = [GROUP_TO_ROLE[g] for g in groups if g in GROUP_TO_ROLE]
    if group_roles and db_role not in group_roles:
        logger.warning(
            "role_drift_between_cognito_and_database",
            database_role=db_role.value,
            token_groups=list(groups),
            resolved=db_role.value,
        )
    return db_role


async def get_current_context(
    request: Request,
    token: Annotated[VerifiedToken, Depends(get_verified_token)],
) -> TenantContext:
    """Build the authorisation context from the database.

    The tenant lookup is the one query that cannot be tenant-scoped — the
    tenant is its output — so it runs in a system session. Everything
    downstream of it is scoped.
    """
    correlation_id = get_correlation_id() or "unknown"
    factory = request.app.state.session_factory

    async with system_session(factory) as session:
        ctx = await TenantDirectory(session).build_context(token.subject, correlation_id)

    if ctx is None:
        # Valid signature, but no active user row: deactivated, deleted, or
        # never provisioned. The token is genuine and still worthless.
        log_unattributable_auth_failure(
            action=AuditAction.LOGIN_FAILURE,
            correlation_id=correlation_id,
            reason="no active user for subject",
            source_ip=_client_ip(request),
        )
        raise AuthenticationError("no active user for token subject")

    resolved = _resolve_role(ctx.role, token.groups)
    if resolved is not ctx.role:  # pragma: no cover - defensive
        ctx = TenantContext(
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            role=resolved,
            department_ids=ctx.department_ids,
            correlation_id=ctx.correlation_id,
        )

    request.state.tenant_context = ctx
    return ctx


CurrentContext = Annotated[TenantContext, Depends(get_current_context)]


async def get_db(request: Request, ctx: CurrentContext) -> AsyncIterator[AsyncSession]:
    """A tenant-bound session with RLS applied and a transaction open."""
    async with tenant_session(request.app.state.session_factory, ctx) as session:
        yield session


DbSession = Annotated[AsyncSession, Depends(get_db)]


def require_role(minimum: Role):  # type: ignore[no-untyped-def]
    """Dependency factory enforcing a minimum role."""

    async def _dependency(ctx: CurrentContext) -> TenantContext:
        if not ctx.has_role(minimum):
            logger.warning(
                "insufficient_role",
                required=minimum.value,
                actual=ctx.role.value,
                user_id=str(ctx.user_id),
            )
            raise AuthorizationError(
                "insufficient role", required=minimum.value, actual=ctx.role.value
            )
        return ctx

    return _dependency


RequireAdmin = Annotated[TenantContext, Depends(require_role(Role.ADMIN))]
RequireDeptAdmin = Annotated[TenantContext, Depends(require_role(Role.DEPT_ADMIN))]


def require_department_access(ctx: TenantContext, department_id: UUID) -> None:
    """Raise unless the caller holds a grant to this department.

    Admins pass for any department **in their own tenant** — the tenant filter
    is applied separately and unconditionally, so this never widens across
    tenants.
    """
    if not ctx.can_access_department(DepartmentId(department_id)):
        logger.warning(
            "department_access_denied",
            department_id=str(department_id),
            user_id=str(ctx.user_id),
            tenant_id=str(ctx.tenant_id),
        )
        raise AuthorizationError(
            "no grant for department",
            department_id=str(department_id),
            user_id=str(ctx.user_id),
        )
