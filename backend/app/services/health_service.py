"""Health and readiness orchestration service."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

from app.config.settings import Settings
from app.core.constants import API_V1_PREFIX, PART_STATUS, SERVICE_DESCRIPTION
from app.database.redis import check_redis_health
from app.database.session import check_database_health


def get_app_info(settings: Settings) -> dict[str, str]:
    """Return safe, public metadata about the running service."""
    return {
        "name": settings.app_name,
        "description": SERVICE_DESCRIPTION,
        "version": settings.app_version,
        "environment": settings.environment,
        "status": PART_STATUS,
        "api_prefix": API_V1_PREFIX,
        "docs_url": "/docs",
    }


def get_liveness(settings: Settings) -> dict[str, str]:
    """Return lightweight process liveness status."""
    return {
        "status": "alive",
        "service": settings.app_name,
        "version": settings.app_version,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def get_readiness(settings: Settings) -> tuple[bool, dict[str, Any]]:
    """Run actual connectivity checks for PostgreSQL and Redis concurrently."""
    with ThreadPoolExecutor(max_workers=2) as executor:
        db_future = executor.submit(check_database_health)
        redis_future = executor.submit(check_redis_health)
        db_status = db_future.result()
        redis_status = redis_future.result()

    is_ready = db_status["status"] == "up" and redis_status["status"] == "up"
    payload = {
        "status": "ready" if is_ready else "not_ready",
        "service": settings.app_name,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "dependencies": {
            "postgresql": db_status,
            "redis": redis_status,
        },
    }
    return is_ready, payload
