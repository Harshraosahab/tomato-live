"""Durable Redis Streams dispatch queue with consumer groups and restart recovery."""

import uuid
from datetime import datetime, timezone
from typing import Any

from redis import Redis
from redis.exceptions import RedisError, ResponseError

from app.config.settings import Settings
from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.models.mixins import utc_now

logger = get_logger(__name__)


def _dlq_stream_key(settings: Settings) -> str:
    return f"{settings.dispatch_stream_key}:dlq"


def _resolve_now(now: datetime | None) -> datetime:
    if now is None:
        return utc_now()
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def ensure_consumer_group(
    redis: Redis,
    *,
    stream_key: str,
    group_name: str,
) -> None:
    """Create the Redis Stream and consumer group idempotently from ID `0`."""
    try:
        redis.xgroup_create(stream_key, group_name, id="0", mkstream=True)
        logger.info(
            "Created dispatch Redis Stream consumer group",
            extra={"stream_key": stream_key, "group_name": group_name},
        )
    except ResponseError as exc:
        if "BUSYGROUP" in str(exc):
            return
        raise


def publish_dispatch_job(
    redis: Redis,
    *,
    order_id: uuid.UUID | str,
    event_type: str,
    settings: Settings,
    attempt: int = 0,
    trigger_offer_id: uuid.UUID | str | None = None,
    event_id: str | None = None,
    created_at: datetime | None = None,
) -> dict[str, str]:
    """Publish a durable dispatch job onto the configured Redis Stream.

    Raises AppException (503 SERVICE_UNAVAILABLE) if Redis is unavailable so callers
    never silently report a successful enqueue.
    """
    stream_key = settings.dispatch_stream_key
    group_name = settings.dispatch_consumer_group
    now_dt = _resolve_now(created_at)
    resolved_event_id = event_id or str(uuid.uuid4())

    fields: dict[str, str] = {
        "event_id": resolved_event_id,
        "order_id": str(order_id),
        "event_type": event_type,
        "created_at": now_dt.isoformat(),
        "attempt": str(attempt),
        "trigger_offer_id": str(trigger_offer_id) if trigger_offer_id else "",
    }

    try:
        ensure_consumer_group(redis, stream_key=stream_key, group_name=group_name)
        message_id = redis.xadd(stream_key, fields)
    except RedisError as exc:
        logger.error(
            "Failed to publish dispatch job to Redis Stream",
            extra={
                "stream_key": stream_key,
                "order_id": str(order_id),
                "event_type": event_type,
                "event_id": resolved_event_id,
                "error_type": type(exc).__name__,
            },
        )
        raise AppException(
            message="Dispatch queue is temporarily unavailable.",
            code="SERVICE_UNAVAILABLE",
            status_code=503,
        ) from exc

    logger.info(
        "Published dispatch job to Redis Stream",
        extra={
            "stream_key": stream_key,
            "message_id": str(message_id),
            "event_id": resolved_event_id,
            "order_id": str(order_id),
            "event_type": event_type,
            "attempt": attempt,
        },
    )
    return {"message_id": str(message_id), **fields}


def _normalize_entries(entries: list[Any]) -> list[tuple[str, dict[str, str]]]:
    normalized: list[tuple[str, dict[str, str]]] = []
    for entry in entries:
        if not entry or len(entry) != 2:
            continue
        msg_id, raw_fields = entry
        if raw_fields is None:
            continue
        fields = {str(k): str(v) for k, v in raw_fields.items()}
        normalized.append((str(msg_id), fields))
    return normalized


def read_new_jobs(
    redis: Redis,
    *,
    consumer_name: str,
    settings: Settings,
    count: int = 10,
    block_ms: int | None = None,
) -> list[tuple[str, dict[str, str]]]:
    """Read new (never-delivered) jobs from the dispatch consumer group."""
    stream_key = settings.dispatch_stream_key
    group_name = settings.dispatch_consumer_group
    timeout_ms = settings.dispatch_worker_block_ms if block_ms is None else block_ms

    ensure_consumer_group(redis, stream_key=stream_key, group_name=group_name)
    response = redis.xreadgroup(
        groupname=group_name,
        consumername=consumer_name,
        streams={stream_key: ">"},
        count=count,
        block=timeout_ms,
    )
    if not response:
        return []

    messages: list[tuple[str, dict[str, str]]] = []
    for _stream, entries in response:
        messages.extend(_normalize_entries(entries))
    return messages


def reclaim_pending_jobs(
    redis: Redis,
    *,
    consumer_name: str,
    settings: Settings,
    min_idle_ms: int | None = None,
    count: int = 10,
) -> list[tuple[str, dict[str, str]]]:
    """Recover idle/unacknowledged jobs left in the consumer group PEL after restarts."""
    stream_key = settings.dispatch_stream_key
    group_name = settings.dispatch_consumer_group
    idle_ms = settings.dispatch_pending_idle_ms if min_idle_ms is None else min_idle_ms

    ensure_consumer_group(redis, stream_key=stream_key, group_name=group_name)
    result = redis.xautoclaim(
        name=stream_key,
        groupname=group_name,
        consumername=consumer_name,
        min_idle_time=idle_ms,
        start_id="0-0",
        count=count,
    )
    # redis-py returns (next_start_id, messages[, deleted_ids])
    entries = result[1] if result and len(result) >= 2 else []
    reclaimed = _normalize_entries(entries)
    if reclaimed:
        logger.info(
            "Reclaimed pending dispatch jobs from Redis Stream",
            extra={
                "stream_key": stream_key,
                "group_name": group_name,
                "consumer_name": consumer_name,
                "count": len(reclaimed),
            },
        )
    return reclaimed


def ack_job(
    redis: Redis,
    message_id: str,
    *,
    settings: Settings,
) -> int:
    """Acknowledge a processed or terminally-resolved dispatch message."""
    return int(
        redis.xack(
            settings.dispatch_stream_key,
            settings.dispatch_consumer_group,
            message_id,
        )
    )


def handle_failed_job(
    redis: Redis,
    *,
    message_id: str,
    fields: dict[str, str],
    error: Exception,
    settings: Settings,
) -> str:
    """Retry transient failures up to `dispatch_job_max_retries`, then record in DLQ.

    Always acknowledges the original message after successfully enqueueing the retry
    or DLQ entry so poison messages cannot loop indefinitely in the PEL.
    """
    try:
        attempt = int(fields.get("attempt", "0"))
    except (TypeError, ValueError):
        attempt = 0

    order_id = fields.get("order_id", "")
    event_type = fields.get("event_type", "unknown")
    event_id = fields.get("event_id") or str(uuid.uuid4())
    trigger_offer_id = fields.get("trigger_offer_id") or None

    if attempt < settings.dispatch_job_max_retries and order_id:
        next_attempt = attempt + 1
        publish_dispatch_job(
            redis,
            order_id=order_id,
            event_type=event_type,
            settings=settings,
            attempt=next_attempt,
            trigger_offer_id=trigger_offer_id,
            event_id=event_id,
        )
        ack_job(redis, message_id, settings=settings)
        logger.warning(
            "Re-enqueued failed dispatch job for retry",
            extra={
                "order_id": order_id,
                "event_id": event_id,
                "attempt": next_attempt,
                "max_retries": settings.dispatch_job_max_retries,
                "error_type": type(error).__name__,
            },
        )
        return "retried"

    dlq_key = _dlq_stream_key(settings)
    dlq_fields = {
        **{str(k): str(v) for k, v in fields.items()},
        "original_message_id": str(message_id),
        "failed_at": utc_now().isoformat(),
        "error_type": type(error).__name__,
    }
    redis.xadd(dlq_key, dlq_fields)
    ack_job(redis, message_id, settings=settings)
    logger.error(
        "Dispatch job exhausted retries and moved to DLQ",
        extra={
            "dlq_stream": dlq_key,
            "order_id": order_id,
            "event_id": event_id,
            "attempt": attempt,
            "error_type": type(error).__name__,
        },
    )
    return "dead_lettered"
