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

from app.clients.euri import EuriClient
from app.core.exceptions import GatewayError
from app.core.logging import get_logger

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


@router.get("/ready", response_model=ReadinessResponse, summary="Readiness probe")
async def readiness(request: Request, response: Response) -> ReadinessResponse:
    client: EuriClient = request.app.state.euri
    checks = [await _check_gateway(client)]

    # Postgres, Qdrant, and Redis checks are appended here in Phase 2, once
    # their clients exist. The shape is already a list so adding them is
    # additive rather than a rewrite.

    ready = all(check.state != "unhealthy" for check in checks)
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        logger.warning(
            "readiness_failed",
            failed=[c.name for c in checks if c.state == "unhealthy"],
        )
    return ReadinessResponse(status="ready" if ready else "not_ready", checks=checks)
