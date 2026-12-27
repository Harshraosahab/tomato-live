"""Real-time order tracking event publishing, replay, authorization, and snapshot builder.

Architecture:
- PostgreSQL remains the authoritative source of order/assignment state.
- Redis Streams (`order:tracking:stream:<order_id>`) provide durable, ordered replay
  for SSE reconnects via `Last-Event-ID`.
- Redis Pub/Sub (`order:tracking:channel:<order_id>`) provides low-latency push to
  active SSE subscribers with zero DB polling.
- All publish calls execute strictly AFTER the corresponding DB transaction commits.
- Payloads never contain customer/rider PII (email, phone, full name, password hash).
"""

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.auth_dependencies import is_read_only_demo_admin
from app.config.settings import Settings
from app.core.constants import DEMO_ORDER_KEY_PREFIX
from app.core.exceptions import AppException, ForbiddenError, NotFoundError
from app.core.logging import get_logger
from app.models.enums import OrderStatus, UserRole
from app.models.mixins import utc_now
from app.models.order import Order
from app.models.rider import RiderProfile
from app.models.user import User
from app.schemas.order import OrderStatusHistoryResponse
from app.schemas.tracking import (
    TrackingDestinationSummary,
    TrackingRestaurantSummary,
    TrackingRiderSummary,
    TrackingSnapshotResponse,
)
from app.services.eta_service import calculate_order_eta
from app.services.order_state_machine import to_external_status
from app.services.rider_location_service import get_rider_latest_location

logger = get_logger(__name__)

TERMINAL_ORDER_STATUSES = frozenset({OrderStatus.DELIVERED, OrderStatus.CANCELLED})


def tracking_channel_name(order_id: uuid.UUID | str, settings: Settings) -> str:
    return f"{settings.tracking_channel_prefix}channel:{order_id}"


def tracking_stream_key(order_id: uuid.UUID | str, settings: Settings) -> str:
    return f"{settings.tracking_channel_prefix}stream:{order_id}"


def _dedup_key(event_id: str, settings: Settings) -> str:
    return f"{settings.tracking_channel_prefix}pub_dedup:{event_id}"


def _last_loc_key(rider_id: uuid.UUID | str, settings: Settings) -> str:
    return f"{settings.tracking_channel_prefix}last_loc:{rider_id}"


def _resolve_now(now: datetime | None) -> datetime:
    if now is None:
        return utc_now()
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def format_sse_event(
    *,
    event_type: str,
    data: dict[str, Any],
    event_id: str | None = None,
) -> str:
    """Serialize a Server-Sent Event frame matching the WHATWG EventSource format."""
    lines: list[str] = []
    if event_id:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event_type}")
    lines.append(f"data: {json.dumps(data, separators=(',', ':'), default=str)}")
    return "\n".join(lines) + "\n\n"


def format_sse_comment(comment: str = "heartbeat") -> str:
    return f": {comment}\n\n"


def authorize_order_tracking(
    db: Session,
    *,
    order_id: uuid.UUID,
    actor: User,
) -> Order:
    """Authorize access to an order's live tracking stream and snapshot.

    Rules:
    - ADMIN: any existing order.
    - CUSTOMER: only their own order (`404` otherwise to conceal existence).
    - RESTAURANT: only orders belonging to a restaurant they own (`404` otherwise).
    - RIDER: only orders assigned to them (`403` for unrelated riders).
    """
    order = db.scalar(
        select(Order)
        .where(Order.id == order_id)
        .options(
            selectinload(Order.restaurant),
            selectinload(Order.assigned_rider),
            selectinload(Order.status_history),
        )
    )
    if order is None:
        raise NotFoundError("Order not found.")

    if actor.role == UserRole.ADMIN:
        if is_read_only_demo_admin(actor) and not order.idempotency_key.startswith(DEMO_ORDER_KEY_PREFIX):
            raise NotFoundError("Order not found.")
        return order
    if actor.role == UserRole.CUSTOMER:
        if order.customer_user_id != actor.id:
            raise NotFoundError("Order not found.")
        return order
    if actor.role == UserRole.RESTAURANT:
        if order.restaurant is None or order.restaurant.owner_user_id != actor.id:
            raise NotFoundError("Order not found.")
        return order
    if actor.role == UserRole.RIDER:
        profile = db.scalar(select(RiderProfile).where(RiderProfile.user_id == actor.id))
        if profile is None or order.assigned_rider_id != profile.id:
            raise ForbiddenError("You can only track orders assigned to you.")
        return order

    raise ForbiddenError("Not authorized to track this order.")


def build_tracking_snapshot(
    db: Session,
    redis: Redis | None,
    *,
    order_id: uuid.UUID,
    settings: Settings,
    now: datetime | None = None,
) -> TrackingSnapshotResponse:
    """Build an authoritative tracking snapshot without leaking customer or rider PII."""
    now_dt = _resolve_now(now)
    order = db.scalar(
        select(Order)
        .where(Order.id == order_id)
        .options(
            selectinload(Order.restaurant),
            selectinload(Order.assigned_rider),
            selectinload(Order.status_history),
        )
    )
    if order is None or order.restaurant is None:
        raise NotFoundError("Order not found.")

    rider_summary: TrackingRiderSummary | None = None
    rider_location: dict[str, Any] | None = None
    location_available = False

    if order.assigned_rider is not None:
        rider_summary = TrackingRiderSummary(
            rider_id=order.assigned_rider.id,
            vehicle_type=order.assigned_rider.vehicle_type,
        )
        if redis is not None:
            try:
                latest = get_rider_latest_location(
                    redis,
                    order.assigned_rider.id,
                    settings=settings,
                    now=now_dt,
                )
                if latest is not None:
                    rider_location = {
                        "rider_id": latest["rider_id"],
                        "lat": latest["lat"],
                        "lng": latest["lng"],
                        "accuracy": latest["accuracy"],
                        "heading": latest["heading"],
                        "speed": latest["speed"],
                        "recorded_at": latest["recorded_at"],
                        "last_seen_at": latest["last_seen_at"],
                        "age_seconds": latest["age_seconds"],
                        "location_fresh": latest["location_fresh"],
                        "is_stale": latest["is_stale"],
                        "presence_status": latest["presence_status"],
                    }
                    location_available = bool(latest["location_fresh"])
            except (AppException, RedisError) as exc:
                logger.warning(
                    "Unable to fetch rider location for tracking snapshot",
                    extra={"order_id": str(order.id), "error_type": type(exc).__name__},
                )

    eta = calculate_order_eta(order, rider_location, settings=settings, now=now_dt)

    # Attach privacy-safe batch info when this order belongs to a batch
    # (zero other customer PII, addresses, or unrelated order IDs).
    batch_info: dict[str, Any] | None = None
    try:
        from app.services.batch_service import build_batch_tracking_info

        batch_info = build_batch_tracking_info(db, order_id=order.id)
    except Exception:
        batch_info = None

    last_event_id: str | None = None
    if redis is not None:
        try:
            tail = redis.xrevrange(tracking_stream_key(order.id, settings), count=1)
            if tail:
                last_event_id = str(tail[0][0])
        except (RedisError, AttributeError):
            last_event_id = None

    return TrackingSnapshotResponse(
        order_id=order.id,
        order_status=order.order_status,
        external_status=to_external_status(order.order_status),
        restaurant=TrackingRestaurantSummary(
            id=order.restaurant.id,
            name=order.restaurant.name,
            address=order.restaurant.address,
            latitude=order.restaurant.latitude,
            longitude=order.restaurant.longitude,
        ),
        destination=TrackingDestinationSummary(
            address=order.delivery_address,
            latitude=order.delivery_latitude,
            longitude=order.delivery_longitude,
        ),
        assigned_rider=rider_summary,
        rider_location=rider_location,
        location_available=location_available,
        eta=eta,
        batch_info=batch_info,
        status_history=[
            OrderStatusHistoryResponse.model_validate(h) for h in order.status_history
        ],
        is_terminal=order.order_status in TERMINAL_ORDER_STATUSES,
        snapshot_at=now_dt,
        last_event_id=last_event_id,
    )


def publish_tracking_event_with_status(
    redis: Redis | None,
    *,
    order_id: uuid.UUID | str,
    event_type: str,
    payload: dict[str, Any],
    settings: Settings,
    event_id: str | None = None,
    now: datetime | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Append event to Redis replay stream and broadcast over Pub/Sub (post-commit only).

    Returns `(envelope, status)` where status is one of:
    - `"published"`: written to Redis Stream (Pub/Sub push attempted best-effort).
    - `"duplicate"`: skipped because `event_id` was already claimed in dedup window.
    - `"failed"`: Redis error prevented stream write (dedup claim cleared so retry works).
    - `"skipped"`: Redis client is `None`.
    """
    if redis is None:
        return None, "skipped"

    now_dt = _resolve_now(now)
    stable_event_id = event_id or str(uuid.uuid4())
    stream_key = tracking_stream_key(order_id, settings)
    channel = tracking_channel_name(order_id, settings)
    dedup_key = _dedup_key(stable_event_id, settings)
    claimed = False

    try:
        # Prevent duplicate event publishing on worker retries (short TTL marker).
        claimed = bool(redis.set(dedup_key, "1", ex=300, nx=True))
        if not claimed:
            logger.info(
                "Skipped duplicate tracking event publication",
                extra={"order_id": str(order_id), "event_type": event_type, "event_id": stable_event_id},
            )
            return None, "duplicate"

        envelope_core: dict[str, Any] = {
            "event_id": stable_event_id,
            "event_type": event_type,
            "order_id": str(order_id),
            "timestamp": now_dt.isoformat(),
            "payload": payload,
        }
        stream_id = redis.xadd(
            stream_key,
            {"event_type": event_type, "envelope": json.dumps(envelope_core, separators=(",", ":"), default=str)},
            maxlen=settings.tracking_event_history_maxlen,
            approximate=True,
        )
        redis.expire(stream_key, settings.tracking_event_history_ttl_seconds)

        envelope = {"id": str(stream_id), **envelope_core}
    except RedisError as exc:
        # Release dedup claim when XADD did not succeed so subsequent retries are not dropped.
        if claimed:
            try:
                redis.delete(dedup_key)
            except RedisError:
                pass
        logger.warning(
            "Failed to publish tracking event to Redis",
            extra={
                "order_id": str(order_id),
                "event_type": event_type,
                "event_id": stable_event_id,
                "error_type": type(exc).__name__,
            },
        )
        return None, "failed"

    # Stream write is durable; Pub/Sub failure only affects immediate push (reconnect replays).
    try:
        redis.publish(channel, json.dumps(envelope, separators=(",", ":"), default=str))
    except RedisError as exc:
        logger.warning(
            "Tracking event persisted to stream but Pub/Sub push failed",
            extra={
                "order_id": str(order_id),
                "event_type": event_type,
                "event_id": stable_event_id,
                "error_type": type(exc).__name__,
            },
        )
    return envelope, "published"


def publish_tracking_event(
    redis: Redis | None,
    *,
    order_id: uuid.UUID | str,
    event_type: str,
    payload: dict[str, Any],
    settings: Settings,
    event_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Backward-compatible wrapper returning the published envelope or `None`."""
    envelope, _ = publish_tracking_event_with_status(
        redis,
        order_id=order_id,
        event_type=event_type,
        payload=payload,
        settings=settings,
        event_id=event_id,
        now=now,
    )
    return envelope


def replay_events_since(
    redis: Redis | None,
    *,
    order_id: uuid.UUID | str,
    last_event_id: str,
    settings: Settings,
) -> list[dict[str, Any]]:
    """Replay durable tracking events strictly after `last_event_id` from Redis Stream."""
    if redis is None or not last_event_id:
        return []
    cleaned_id = last_event_id.strip()
    if not cleaned_id:
        return []
    stream_key = tracking_stream_key(order_id, settings)
    try:
        entries = redis.xrange(stream_key, min=f"({cleaned_id}", max="+")
    except RedisError as exc:
        logger.warning(
            "Unable to replay tracking events from Redis Stream",
            extra={"order_id": str(order_id), "last_event_id": cleaned_id, "error_type": type(exc).__name__},
        )
        return []

    replayed: list[dict[str, Any]] = []
    for msg_id, fields in entries:
        raw_env = fields.get("envelope") if isinstance(fields, dict) else None
        if not raw_env:
            continue
        try:
            env = json.loads(raw_env)
            env["id"] = str(msg_id)
            replayed.append(env)
        except (TypeError, ValueError):
            continue
    return replayed


def should_publish_rider_location(
    redis: Redis | None,
    *,
    rider_id: uuid.UUID | str,
    lat: float,
    lng: float,
    settings: Settings,
) -> bool:
    """Suppress redundant tracking broadcasts when GPS coordinates are unchanged (~1m precision)."""
    if redis is None:
        return False
    coord_sig = f"{round(lat, 5)}:{round(lng, 5)}"
    key = _last_loc_key(rider_id, settings)
    try:
        prev = redis.get(key)
        if prev == coord_sig:
            return False
        redis.set(key, coord_sig, ex=settings.rider_stale_after_seconds * 4)
        return True
    except RedisError:
        return True
