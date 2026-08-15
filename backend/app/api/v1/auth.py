"""Authentication and identity endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api.deps import CurrentContext, RequireAdmin
from app.core.context import Role

router = APIRouter(prefix="/auth", tags=["auth"])


class IdentityResponse(BaseModel):
    """Who the server believes the caller is.

    Every field here is resolved server-side from the database. None of it is
    read back from the token, so the client cannot influence it — which is
    also why this endpoint is a useful smoke test for the whole auth path.
    """

    user_id: UUID
    tenant_id: UUID
    role: Role
    department_ids: list[UUID] = Field(
        description="Departments this user may read. Empty means no document access."
    )
    correlation_id: str


@router.get("/me", response_model=IdentityResponse, summary="Resolved caller identity")
async def me(ctx: CurrentContext) -> IdentityResponse:
    return IdentityResponse(
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        role=ctx.role,
        department_ids=sorted(ctx.department_ids),
        correlation_id=ctx.correlation_id,
    )


class AdminPingResponse(BaseModel):
    ok: bool = True
    role: Role


@router.get(
    "/admin-check",
    response_model=AdminPingResponse,
    summary="Admin-only probe",
    description="Exists so role enforcement is exercised end to end by tests and smoke checks.",
)
async def admin_check(ctx: RequireAdmin) -> AdminPingResponse:
    return AdminPingResponse(role=ctx.role)
