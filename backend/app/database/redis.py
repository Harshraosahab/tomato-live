"""Redis client connection lifecycle and readiness check."""

import time
from typing import Any

from redis import Redis
from redis.exceptions import RedisError

from app.config.settings import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_redis_client: Redis | None = None


def create_redis_client(settings: Settings) -> Redis:
    """Create a configured Redis client without blocking on unavailable hosts."""
    return Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=settings.redis_socket_timeout,
        socket_timeout=settings.redis_socket_timeout,
    )


def init_redis(settings: Settings | None = None) -> Redis:
    """Initialize global Redis client."""
    global _redis_client

    if _redis_client is None:
        cfg = settings or get_settings()
        _redis_client = create_redis_client(cfg)
        logger.info("Redis client initialized")

    return _redis_client


def get_redis_client() -> Redis:
    """Return the initialized Redis client, creating it lazily if needed."""
    if _redis_client is None:
        return init_redis()
    return _redis_client


def close_redis() -> None:
    """Close the global Redis client cleanly."""
    global _redis_client

    if _redis_client is not None:
        try:
            _redis_client.close()
        except RedisError:
            pass
        logger.info("Redis client closed")
    _redis_client = None


def get_redis() -> Redis:
    """FastAPI dependency returning the managed Redis client."""
    return get_redis_client()


def check_redis_health() -> dict[str, Any]:
    """Verify actual Redis connectivity by sending a PING command."""
    start = time.perf_counter()
    try:
        client = get_redis_client()
        pong = client.ping()
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        if pong:
            return {
                "status": "up",
                "latency_ms": latency_ms,
                "message": "Redis connection verified",
            }
        return {
            "status": "down",
            "latency_ms": latency_ms,
            "message": "Redis did not respond with PONG",
        }
    except RedisError as exc:
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        logger.warning(
            "Redis readiness check failed",
            extra={"error_type": type(exc).__name__, "latency_ms": latency_ms},
        )
        return {
            "status": "down",
            "latency_ms": latency_ms,
            "message": "Redis server is unreachable",
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        logger.warning(
            "Unexpected error during Redis readiness check",
            extra={"error_type": type(exc).__name__, "latency_ms": latency_ms},
        )
        return {
            "status": "down",
            "latency_ms": latency_ms,
            "message": "Redis readiness check failed",
        }
