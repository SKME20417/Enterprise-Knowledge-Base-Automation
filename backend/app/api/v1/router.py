"""API v1 router aggregation.

Literal-prefix routers are registered before any router with dynamic path
segments, so a static path can never be swallowed by a `/{id}` route.
"""

from fastapi import APIRouter

from app.api.v1 import health

api_router = APIRouter()
api_router.include_router(health.router)
