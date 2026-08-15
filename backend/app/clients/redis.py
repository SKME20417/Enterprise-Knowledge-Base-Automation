"""Redis client factory.

Used for the semantic answer cache, rate-limit counters, and budget accounting
from Phase 9/10. Here we establish the connection pool and a health check.
"""

from __future__ import annotations

from redis.asyncio import ConnectionPool, Redis

from app.core.config import Settings
from app.core.exceptions import ExternalServiceError
from app.core.logging import get_logger

logger = get_logger(__name__)


def create_redis_pool(settings: Settings) -> ConnectionPool:
    return ConnectionPool.from_url(
        settings.redis_url,
        max_connections=50,
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=5,
        health_check_interval=30,
    )


def create_redis(pool: ConnectionPool) -> Redis:
    return Redis(connection_pool=pool)


async def ping(client: Redis) -> None:
    """Raise if Redis is unreachable.

    Note for Phase 9: when Redis is down, rate limiting must fail **closed**.
    A limiter that silently allows everything because its backing store is
    unavailable is worse than no limiter, because it looks like it works.
    """
    try:
        await client.ping()
    except Exception as exc:
        raise ExternalServiceError(f"redis unreachable: {exc}") from exc
