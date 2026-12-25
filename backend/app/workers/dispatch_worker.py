"""Standalone background dispatch worker consuming Redis Streams (`dispatch:jobs`).

Run independently from Uvicorn:
    cd backend
    .\\venv\\Scripts\\python.exe -m app.workers.dispatch_worker

Responsibilities (Part 7):
- Ensure the durable Redis Stream consumer group exists on startup.
- Expire unanswered delivery offers after `DISPATCH_OFFER_EXPIRY_SECONDS` (default 30s)
  and re-enqueue the order for the next eligible rider.
- Reclaim idle/unacknowledged pending messages after worker crashes or restarts.
- Consume new dispatch jobs via consumer group (`XREADGROUP`) and select the nearest
  eligible rider via Part 6 `find_nearby_riders()`.
- Shut down cleanly on SIGINT / SIGTERM.
"""

import asyncio
import os
import signal
import socket
from collections.abc import Callable
from datetime import datetime
from typing import Any

from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from app.config.settings import Settings, get_settings
from app.core.logging import get_logger, setup_logging
from app.database.redis import close_redis, get_redis_client, init_redis
from app.database.session import dispose_db, get_session_factory, init_db
from app.services.dispatch_outbox_service import publish_pending_outbox_events
from app.services.dispatch_queue_service import (
    ack_job,
    ensure_consumer_group,
    handle_failed_job,
    read_new_jobs,
    reclaim_pending_jobs,
)
from app.services.dispatch_service import expire_overdue_offers, process_dispatch_job
from app.services.surge_service import prioritize_dispatch_jobs

logger = get_logger(__name__)


def build_consumer_name(settings: Settings) -> str:
    configured = settings.dispatch_consumer_name.strip()
    if configured:
        return configured
    return f"worker-{socket.gethostname()}-{os.getpid()}"


def run_dispatch_worker_cycle(
    settings: Settings,
    *,
    consumer_name: str,
    session_factory: Callable[[], Session] | None = None,
    redis_client: Redis | None = None,
    now: datetime | None = None,
    block_ms: int | None = None,
) -> dict[str, Any]:
    """Execute one complete dispatch worker cycle (expiry -> outbox publish -> reclaim -> consume)."""
    summary: dict[str, Any] = {
        "expired_count": 0,
        "outbox_published_count": 0,
        "outbox_failed_count": 0,
        "reclaimed_count": 0,
        "processed_count": 0,
        "outcomes": [],
        "error": None,
    }

    try:
        factory = session_factory or get_session_factory()
        redis = redis_client or get_redis_client()

        # 1. Worker-driven 30s offer expiry sweep (writes `offer_expired` outbox events atomically).
        db = factory()
        try:
            expiry_res = expire_overdue_offers(db, redis, settings=settings, now=now)
            summary["expired_count"] = expiry_res["expired_count"]
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

        # 2. Publish pending transactional outbox events to Redis Streams (at-least-once).
        outbox_res = publish_pending_outbox_events(
            factory,
            redis,
            settings=settings,
            now=now,
        )
        summary["outbox_published_count"] = outbox_res["published_count"]
        summary["outbox_failed_count"] = outbox_res["failed_count"]

        ensure_consumer_group(
            redis,
            stream_key=settings.dispatch_stream_key,
            group_name=settings.dispatch_consumer_group,
        )

        # 3. Recover idle/unacknowledged messages left behind by crashed/restarted workers.
        reclaimed = reclaim_pending_jobs(
            redis,
            consumer_name=consumer_name,
            settings=settings,
        )
        summary["reclaimed_count"] = len(reclaimed)

        # 3. Consume new jobs from the consumer group.
        fresh = read_new_jobs(
            redis,
            consumer_name=consumer_name,
            settings=settings,
            block_ms=block_ms,
        )

        ordered_jobs = prioritize_dispatch_jobs(
            [*reclaimed, *fresh],
            session_factory=factory,
            redis=redis,
            settings=settings,
            now=now,
        )

        for message_id, fields in ordered_jobs:
            job_db = factory()
            try:
                outcome = process_dispatch_job(
                    job_db,
                    redis,
                    job=fields,
                    settings=settings,
                    now=now,
                )
                ack_job(redis, message_id, settings=settings)
                summary["processed_count"] += 1
                summary["outcomes"].append(
                    {"message_id": message_id, "outcome": outcome["outcome"]}
                )
            except Exception as exc:
                job_db.rollback()
                logger.warning(
                    "Dispatch job processing failed",
                    extra={
                        "message_id": message_id,
                        "order_id": fields.get("order_id"),
                        "error_type": type(exc).__name__,
                    },
                )
                try:
                    failure_action = handle_failed_job(
                        redis,
                        message_id=message_id,
                        fields=fields,
                        error=exc,
                        settings=settings,
                    )
                    summary["outcomes"].append(
                        {"message_id": message_id, "outcome": failure_action}
                    )
                except Exception as retry_exc:
                    logger.error(
                        "Failed handling retry/DLQ for dispatch job; leaving pending for recovery",
                        extra={
                            "message_id": message_id,
                            "error_type": type(retry_exc).__name__,
                        },
                    )
            finally:
                job_db.close()
    except RedisError as exc:
        summary["error"] = type(exc).__name__
        logger.warning(
            "Dispatch worker cycle skipped due to Redis error",
            extra={"error_type": type(exc).__name__},
        )
    except Exception as exc:
        summary["error"] = type(exc).__name__
        logger.warning(
            "Dispatch worker cycle encountered unexpected error",
            extra={"error_type": type(exc).__name__},
        )

    return summary


async def dispatch_worker_loop(
    settings: Settings,
    stop_event: asyncio.Event,
    *,
    consumer_name: str | None = None,
    cycle_fn: Callable[[], dict[str, Any]] | None = None,
) -> None:
    """Continuously run dispatch worker cycles until `stop_event` is set."""
    resolved_consumer = consumer_name or build_consumer_name(settings)
    poll_interval = max(0.1, settings.dispatch_worker_poll_interval_seconds)
    runner = cycle_fn or (
        lambda: run_dispatch_worker_cycle(settings, consumer_name=resolved_consumer)
    )

    logger.info(
        "Dispatch worker started",
        extra={
            "stream_key": settings.dispatch_stream_key,
            "group_name": settings.dispatch_consumer_group,
            "consumer_name": resolved_consumer,
            "offer_expiry_seconds": settings.dispatch_offer_expiry_seconds,
            "search_radius_km": settings.dispatch_search_radius_km,
        },
    )

    while not stop_event.is_set():
        res = await asyncio.to_thread(runner)
        # Sleep briefly only on error or when no work was executed to avoid busy looping.
        if res.get("error") or (
            res.get("processed_count", 0) == 0
            and res.get("expired_count", 0) == 0
            and res.get("outbox_published_count", 0) == 0
        ):
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=poll_interval)
            except TimeoutError:
                continue

    logger.info(
        "Dispatch worker stopped cleanly",
        extra={"consumer_name": resolved_consumer},
    )


async def _run_main() -> None:
    settings = get_settings()
    setup_logging(debug=settings.debug)
    init_db(settings)
    init_redis(settings)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    def _request_stop(*_args: Any) -> None:
        logger.info("Shutdown signal received for dispatch worker")
        loop.call_soon_threadsafe(stop_event.set)

    handled_signals: list[int] = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGBREAK"):
        handled_signals.append(signal.SIGBREAK)
    for sig in handled_signals:
        try:
            signal.signal(sig, _request_stop)
        except (ValueError, OSError):
            pass

    try:
        await dispatch_worker_loop(settings, stop_event)
    finally:
        close_redis()
        dispose_db()


def main() -> None:
    try:
        asyncio.run(_run_main())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
