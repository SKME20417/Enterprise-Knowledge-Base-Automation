"""Health endpoints.

`/health/live`  — is the process alive? Never touches a dependency, so a broken
                  dependency does not cause an unnecessary container restart.
`/health/ready` — can it serve traffic? Checks every dependency it needs.

The distinction matters operationally: liveness failures kill the task,
readiness failures only pull it out of the load balancer.
"""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clients.euri import EuriClient
from app.core.exceptions import GatewayError
from app.core.logging import get_logger
from app.db.session import system_session

logger = get_logger(__name__)
router = APIRouter(prefix="/health", tags=["health"])

CheckState = Literal["healthy", "unhealthy", "skipped"]


class DependencyCheck(BaseModel):
    name: str
    state: CheckState
    latency_ms: int | None = None
    detail: str | None = Field(
        default=None,
        description="Failure reason. Never contains credentials or internal paths.",
    )


class LivenessResponse(BaseModel):
    status: Literal["alive"] = "alive"


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: list[DependencyCheck]


@router.get("/live", response_model=LivenessResponse, summary="Liveness probe")
async def liveness() -> LivenessResponse:
    return LivenessResponse()


async def _check_gateway(client: EuriClient) -> DependencyCheck:
    loop = asyncio.get_running_loop()
    started = loop.time()
    try:
        await client.list_models()
    except GatewayError as exc:
        return DependencyCheck(
            name="euri_gateway",
            state="unhealthy",
            latency_ms=int((loop.time() - started) * 1000),
            detail=exc.client_message,
        )
    return DependencyCheck(
        name="euri_gateway",
        state="healthy",
        latency_ms=int((loop.time() - started) * 1000),
    )


async def _check_database(factory: async_sessionmaker[AsyncSession]) -> DependencyCheck:
    loop = asyncio.get_running_loop()
    started = loop.time()
    try:
        async with system_session(factory) as session:
            await session.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("database_health_check_failed", error_type=type(exc).__name__)
        return DependencyCheck(
            name="postgres",
            state="unhealthy",
            latency_ms=int((loop.time() - started) * 1000),
            # Deliberately generic: a driver error can contain the DSN, and
            # the DSN contains a password.
            detail="database unavailable",
        )
    return DependencyCheck(
        name="postgres", state="healthy", latency_ms=int((loop.time() - started) * 1000)
    )


@router.get("/ready", response_model=ReadinessResponse, summary="Readiness probe")
async def readiness(request: Request, response: Response) -> ReadinessResponse:
    client: EuriClient = request.app.state.euri
    checks = [
        await _check_database(request.app.state.session_factory),
        await _check_gateway(client),
    ]

    # Qdrant and Redis checks are appended here once retrieval and caching land
    # (Phases 6 and 9). The shape is already a list, so that stays additive.

    ready = all(check.state != "unhealthy" for check in checks)
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        logger.warning(
            "readiness_failed",
            failed=[c.name for c in checks if c.state == "unhealthy"],
        )
    return ReadinessResponse(status="ready" if ready else "not_ready", checks=checks)
