"""Transactional outbox enqueueing and reliable Redis Streams publishing.

Guarantees at-least-once delivery of dispatch events written atomically inside
PostgreSQL business transactions:
- `enqueue_outbox_event()` adds a `DispatchOutboxEvent` row to the caller's open
  session WITHOUT committing so order/offer state changes and outbox rows commit
  or roll back together.
- `publish_pending_outbox_events()` claims pending due rows (using
  `FOR UPDATE SKIP LOCKED` on PostgreSQL so multiple publishers claim disjoint
  batches), publishes each stable `event_id` to Redis Streams (`dispatch:jobs`),
  and marks the row `PUBLISHED` only after Redis acknowledges `XADD`.
- On transient Redis failure, rows stay `PENDING` with incremented `attempts`,
  safe `last_error`, and bounded exponential `next_retry_at` backoff so events
  are never permanently abandoned.
"""

import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.config.settings import Settings
from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.models.dispatch import DispatchOutboxEvent
from app.models.enums import OutboxEventStatus
from app.models.mixins import utc_now
from app.services.dispatch_queue_service import publish_dispatch_job
from app.services.tracking_event_service import publish_tracking_event_with_status

logger = get_logger(__name__)

MAX_ERROR_LENGTH = 500
TRACKING_OUTBOX_AGGREGATE_TYPE = "order_tracking"


def publish_committed_tracking_event(
    db: Session,
    redis: Redis | None,
    *,
    order_id: uuid.UUID,
    event_id: str,
    event_type: str,
    payload: dict[str, Any],
    settings: Settings,
    now: datetime | None = None,
) -> str:
    """Attempt immediate low-latency delivery of an ALREADY-COMMITTED tracking outbox event.

    Because the `order_tracking` outbox row was committed inside the same PostgreSQL
    transaction as the order lifecycle change, a crash before this call or a Redis outage
    leaves the row `PENDING` for `publish_pending_outbox_events()` to retry safely.
    """
    now_dt = _resolve_now(now)
    _, pub_status = publish_tracking_event_with_status(
        redis,
        order_id=order_id,
        event_type=event_type,
        payload=payload,
        settings=settings,
        event_id=event_id,
        now=now_dt,
    )
    if pub_status not in ("published", "duplicate"):
        return pub_status

    try:
        db.execute(
            update(DispatchOutboxEvent)
            .where(
                DispatchOutboxEvent.event_id == event_id,
                DispatchOutboxEvent.status == OutboxEventStatus.PENDING,
            )
            .values(
                status=OutboxEventStatus.PUBLISHED,
                published_at=now_dt,
                last_error=None,
                next_retry_at=None,
            )
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning(
            "Unable to mark committed tracking outbox event as published; worker retry will deduplicate",
            extra={
                "order_id": str(order_id),
                "event_type": event_type,
                "event_id": event_id,
                "error_type": type(exc).__name__,
            },
        )
    return pub_status


def _resolve_now(now: datetime | None) -> datetime:
    if now is None:
        return utc_now()
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def compute_backoff_seconds(attempts: int, settings: Settings) -> float:
    """Bounded exponential backoff delay after `attempts` failed publish tries."""
    exponent = max(0, attempts - 1)
    delay = settings.dispatch_outbox_base_backoff_seconds * (2 ** exponent)
    return min(float(settings.dispatch_outbox_max_backoff_seconds), float(delay))


def _sanitize_error_message(exc: Exception) -> str:
    """Store concise, secret-free error details on the outbox row."""
    target = exc.__cause__ if isinstance(exc, AppException) and exc.__cause__ is not None else exc
    raw = f"{type(target).__name__}: {str(target)}"
    # Keep error summaries brief and never store huge tracebacks or multi-line dumps.
    first_line = raw.splitlines()[0] if raw else type(target).__name__
    return first_line[:MAX_ERROR_LENGTH]


def enqueue_outbox_event(
    db: Session,
    *,
    event_type: str,
    aggregate_id: uuid.UUID,
    payload: dict[str, Any] | None = None,
    aggregate_type: str = "order",
    event_id: str | None = None,
    now: datetime | None = None,
) -> DispatchOutboxEvent:
    """Add a pending outbox row to the current DB transaction (does NOT commit)."""
    now_dt = _resolve_now(now)
    stable_event_id = event_id or str(uuid.uuid4())
    event_payload: dict[str, Any] = {
        "event_id": stable_event_id,
        "order_id": str(aggregate_id),
        "event_type": event_type,
        "created_at": now_dt.isoformat(),
        **(payload or {}),
    }

    row = DispatchOutboxEvent(
        event_id=stable_event_id,
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        payload=event_payload,
        status=OutboxEventStatus.PENDING,
        attempts=0,
        last_error=None,
        next_retry_at=None,
        published_at=None,
        created_at=now_dt,
    )
    db.add(row)
    return row


def publish_pending_outbox_events(
    session_factory: Callable[[], Session],
    redis: Redis,
    *,
    settings: Settings,
    batch_size: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Claim and publish due pending outbox events to Redis Streams.

    Uses short transaction boundaries per claim batch so Redis I/O never leaves
    stale failures uncommitted, and `FOR UPDATE SKIP LOCKED` on PostgreSQL so
    concurrent publisher workers claim disjoint rows.
    """
    now_dt = _resolve_now(now)
    limit = batch_size or settings.dispatch_outbox_batch_size

    published_event_ids: list[str] = []
    retry_event_ids: list[str] = []

    db = session_factory()
    try:
        stmt = (
            select(DispatchOutboxEvent)
            .where(
                DispatchOutboxEvent.status == OutboxEventStatus.PENDING,
                or_(
                    DispatchOutboxEvent.next_retry_at.is_(None),
                    DispatchOutboxEvent.next_retry_at <= now_dt,
                ),
            )
            .order_by(DispatchOutboxEvent.created_at.asc())
            .limit(limit)
        )
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)

        rows = db.scalars(stmt).all()
        claimed_count = len(rows)

        for row in rows:
            payload = row.payload or {}
            order_id = str(payload.get("order_id") or row.aggregate_id)
            trigger_offer_id = payload.get("trigger_offer_id") or None
            created_at_raw = payload.get("created_at")
            event_created_at = row.created_at
            if isinstance(created_at_raw, str):
                try:
                    event_created_at = datetime.fromisoformat(created_at_raw.replace("Z", "+00:00"))
                except ValueError:
                    event_created_at = row.created_at

            row.attempts = int(row.attempts) + 1
            if row.aggregate_type == TRACKING_OUTBOX_AGGREGATE_TYPE:
                tracking_payload = {
                    k: v
                    for k, v in payload.items()
                    if k not in ("event_id", "event_type", "created_at")
                }
                _, pub_status = publish_tracking_event_with_status(
                    redis,
                    order_id=order_id,
                    event_type=row.event_type,
                    payload=tracking_payload,
                    settings=settings,
                    event_id=row.event_id,
                    now=event_created_at,
                )
                if pub_status in ("published", "duplicate"):
                    row.status = OutboxEventStatus.PUBLISHED
                    row.published_at = now_dt
                    row.last_error = None
                    row.next_retry_at = None
                    published_event_ids.append(row.event_id)
                else:
                    delay = compute_backoff_seconds(row.attempts, settings)
                    row.status = OutboxEventStatus.PENDING
                    row.last_error = "RedisError: Tracking event stream publish failed"
                    row.next_retry_at = now_dt + timedelta(seconds=delay)
                    retry_event_ids.append(row.event_id)
                continue

            try:
                publish_dispatch_job(
                    redis,
                    order_id=order_id,
                    event_type=row.event_type,
                    event_id=row.event_id,
                    trigger_offer_id=trigger_offer_id,
                    created_at=event_created_at,
                    settings=settings,
                )
            except (AppException, RedisError) as exc:
                delay = compute_backoff_seconds(row.attempts, settings)
                row.status = OutboxEventStatus.PENDING
                row.last_error = _sanitize_error_message(exc)
                row.next_retry_at = now_dt + timedelta(seconds=delay)
                retry_event_ids.append(row.event_id)
                logger.warning(
                    "Outbox event publish failed; scheduled bounded retry",
                    extra={
                        "event_id": row.event_id,
                        "event_type": row.event_type,
                        "order_id": order_id,
                        "attempts": row.attempts,
                        "retry_in_seconds": delay,
                        "error_type": type(exc).__name__,
                    },
                )
            else:
                row.status = OutboxEventStatus.PUBLISHED
                row.published_at = now_dt
                row.last_error = None
                row.next_retry_at = None
                published_event_ids.append(row.event_id)

        if claimed_count > 0:
            db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

    return {
        "checked_at": now_dt.isoformat(),
        "claimed_count": claimed_count,
        "published_count": len(published_event_ids),
        "failed_count": len(retry_event_ids),
        "published_event_ids": published_event_ids,
        "retry_event_ids": retry_event_ids,
    }
