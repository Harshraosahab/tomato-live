"""Lightweight periodic stale-rider presence sweeper (NOT a dispatch queue/worker).

Runs inside the FastAPI lifespan and invokes `detect_and_mark_stale_riders()`
against the shared Redis and PostgreSQL connections every
`RIDER_PRESENCE_SWEEP_INTERVAL_SECONDS` (default 15s). State lives exclusively in
Redis (`riders:last_seen`) and PostgreSQL (`rider_profiles`), making it safe
across restarts and multiple application workers.
"""

import asyncio
from collections.abc import Callable
from typing import Any

from redis import Redis
from sqlalchemy.orm import Session

from app.config.settings import Settings
from app.core.logging import get_logger
from app.database.redis import get_redis_client
from app.database.session import get_session_factory
from app.services.rider_location_service import detect_and_mark_stale_riders

logger = get_logger(__name__)


def run_presence_sweep_once(
    settings: Settings,
    *,
    session_factory: Callable[[], Session] | None = None,
    redis_client: Redis | None = None,
    detector: Callable[..., dict[str, Any]] = detect_and_mark_stale_riders,
) -> dict[str, Any] | None:
    """Execute one stale-rider presence sweep safely using shared connections."""
    db: Session | None = None
    try:
        factory = session_factory or get_session_factory()
        redis = redis_client or get_redis_client()
        db = factory()
        result = detector(db, redis, settings=settings)
        if result["marked_offline"] or result["removed_from_geo"]:
            logger.info(
                "Stale-rider presence sweep completed",
                extra={
                    "marked_offline_count": len(result["marked_offline"]),
                    "removed_from_geo_count": len(result["removed_from_geo"]),
                },
            )
        return result
    except Exception as exc:
        if db is not None:
            db.rollback()
        logger.warning(
            "Stale-rider presence sweep skipped due to error",
            extra={"error_type": type(exc).__name__},
        )
        return None
    finally:
        if db is not None:
            db.close()


async def presence_sweeper_loop(
    settings: Settings,
    stop_event: asyncio.Event,
    *,
    sweep_fn: Callable[[], Any] | None = None,
) -> None:
    """Run stale-rider detection periodically until `stop_event` is set."""
    interval = max(1, settings.rider_presence_sweep_interval_seconds)
    runner = sweep_fn or (lambda: run_presence_sweep_once(settings))
    logger.info(
        "Rider presence sweeper started",
        extra={
            "interval_seconds": interval,
            "stale_after_seconds": settings.rider_stale_after_seconds,
        },
    )

    while not stop_event.is_set():
        await asyncio.to_thread(runner)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except TimeoutError:
            continue

    logger.info("Rider presence sweeper stopped")
