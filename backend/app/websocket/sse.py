"""Server-Sent Events (SSE) async streaming generator for real-time order tracking."""

import asyncio
import json
import time
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request
from redis import Redis
from redis.exceptions import RedisError

from app.config.settings import Settings
from app.core.logging import get_logger
from app.schemas.tracking import TrackingSnapshotResponse
from app.services.tracking_event_service import (
    format_sse_comment,
    format_sse_event,
    replay_events_since,
    tracking_channel_name,
)

logger = get_logger(__name__)

TERMINAL_EVENT_TYPES = frozenset({"order_delivered", "order_cancelled"})
MAX_RECONNECT_ATTEMPTS = 3
SEEN_EVENT_CACHE_SIZE = 500


def _subscribe(redis: Redis, channel: str):
    pubsub = redis.pubsub(ignore_subscribe_messages=True)
    pubsub.subscribe(channel)
    return pubsub


def _safe_close_pubsub(pubsub: Any, channel: str) -> None:
    if pubsub is None:
        return
    try:
        pubsub.unsubscribe(channel)
    except Exception:
        pass
    try:
        pubsub.close()
    except Exception:
        pass


def _remember_event_id(seen: OrderedDict[str, None], event_id: str) -> bool:
    """Return True if newly recorded, False if duplicate (bounded FIFO cache)."""
    if not event_id:
        return True
    if event_id in seen:
        return False
    seen[event_id] = None
    if len(seen) > SEEN_EVENT_CACHE_SIZE:
        seen.popitem(last=False)
    return True


async def stream_order_tracking_events(
    *,
    request: Request | None,
    redis: Redis | None,
    order_id: uuid.UUID,
    initial_snapshot: TrackingSnapshotResponse,
    settings: Settings,
    last_event_id: str | None = None,
    heartbeat_seconds: float | None = None,
    max_events: int | None = None,
) -> AsyncIterator[str]:
    """Yield SSE frames for an authorized order without holding any DB session open.

    Subscribe-before-replay ordering prevents missing events published during
    connection setup or reconnect replay:
    1. If the initial snapshot is already terminal, emit `tracking_snapshot` and exit
       without opening a Redis Pub/Sub subscription.
    2. Subscribe to the Redis Pub/Sub channel FIRST so incoming events are buffered.
    3. Replay missed events strictly after `last_event_id` (or emit `tracking_snapshot`
       for fresh connections / evicted cursors and catch up any events written after the
       snapshot's `last_event_id`).
    4. Drain live Pub/Sub messages, deduplicating by stable `event_id` via a bounded
       FIFO cache. On mid-stream Redis drop, re-subscribe and replay from the last
       emitted Redis Stream ID so brief disconnects do not silently drop events.
    5. Unsubscribe and close Pub/Sub unconditionally in `finally:`.
    """
    channel = tracking_channel_name(order_id, settings)
    hb_interval = (
        float(settings.tracking_sse_heartbeat_seconds)
        if heartbeat_seconds is None
        else float(heartbeat_seconds)
    )
    emitted = 0
    seen_event_ids: OrderedDict[str, None] = OrderedDict()
    last_stream_id: str | None = last_event_id or initial_snapshot.last_event_id

    def _reached_limit() -> bool:
        return max_events is not None and emitted >= max_events

    if initial_snapshot.is_terminal:
        yield format_sse_event(
            event_type="tracking_snapshot",
            data=initial_snapshot.model_dump(mode="json"),
            event_id=initial_snapshot.last_event_id,
        )
        return

    pubsub = None
    reconnect_attempts = 0
    last_activity = time.monotonic()

    try:
        # 1. Subscribe BEFORE replaying/sending snapshot so nothing arriving in between is lost.
        if redis is not None:
            while pubsub is None:
                if request is not None and await request.is_disconnected():
                    logger.info("SSE tracking client disconnected", extra={"order_id": str(order_id)})
                    return
                try:
                    pubsub = await asyncio.to_thread(_subscribe, redis, channel)
                    reconnect_attempts = 0
                except (RedisError, AttributeError) as exc:
                    reconnect_attempts += 1
                    logger.warning(
                        "Redis Pub/Sub subscribe failed for SSE stream",
                        extra={
                            "order_id": str(order_id),
                            "attempt": reconnect_attempts,
                            "error_type": type(exc).__name__,
                        },
                    )
                    if reconnect_attempts == 1:
                        # Still give newly connected clients the authoritative DB snapshot.
                        yield format_sse_event(
                            event_type="tracking_snapshot",
                            data=initial_snapshot.model_dump(mode="json"),
                            event_id=initial_snapshot.last_event_id,
                        )
                        emitted += 1
                        if _reached_limit():
                            return
                    yield "retry: 3000\n\n"
                    if reconnect_attempts >= MAX_RECONNECT_ATTEMPTS:
                        yield format_sse_comment("redis_unavailable")
                        return
                    await asyncio.sleep(0.5)

        # 2. Replay missed events (or emit authoritative snapshot + catch-up).
        replayed: list[dict[str, Any]] = []
        if last_event_id:
            replayed = await asyncio.to_thread(
                replay_events_since,
                redis,
                order_id=order_id,
                last_event_id=last_event_id,
                settings=settings,
            )

        if not last_event_id or not replayed:
            yield format_sse_event(
                event_type="tracking_snapshot",
                data=initial_snapshot.model_dump(mode="json"),
                event_id=initial_snapshot.last_event_id,
            )
            emitted += 1
            if _reached_limit():
                return
            # Catch up any events appended between snapshot build and Pub/Sub subscribe.
            if not last_event_id and initial_snapshot.last_event_id and redis is not None:
                replayed = await asyncio.to_thread(
                    replay_events_since,
                    redis,
                    order_id=order_id,
                    last_event_id=initial_snapshot.last_event_id,
                    settings=settings,
                )

        for env in replayed:
            eid = str(env.get("event_id") or env.get("id") or "")
            if not _remember_event_id(seen_event_ids, eid):
                continue
            if env.get("id"):
                last_stream_id = str(env["id"])
            event_type = str(env.get("event_type", "order_status_updated"))
            yield format_sse_event(
                event_type=event_type,
                data=env,
                event_id=env.get("id"),
            )
            emitted += 1
            last_activity = time.monotonic()
            if event_type in TERMINAL_EVENT_TYPES or _reached_limit():
                return

        if redis is None:
            return

        # 3. Stream live Pub/Sub messages (including any buffered during step 2).
        while True:
            if request is not None and await request.is_disconnected():
                logger.info("SSE tracking client disconnected", extra={"order_id": str(order_id)})
                return

            if pubsub is None:
                try:
                    pubsub = await asyncio.to_thread(_subscribe, redis, channel)
                    reconnect_attempts = 0
                    # Catch up any events published while Pub/Sub was disconnected.
                    if last_stream_id:
                        missed = await asyncio.to_thread(
                            replay_events_since,
                            redis,
                            order_id=order_id,
                            last_event_id=last_stream_id,
                            settings=settings,
                        )
                        for env in missed:
                            eid = str(env.get("event_id") or env.get("id") or "")
                            if not _remember_event_id(seen_event_ids, eid):
                                continue
                            if env.get("id"):
                                last_stream_id = str(env["id"])
                            event_type = str(env.get("event_type", "order_status_updated"))
                            yield format_sse_event(
                                event_type=event_type,
                                data=env,
                                event_id=env.get("id"),
                            )
                            emitted += 1
                            last_activity = time.monotonic()
                            if event_type in TERMINAL_EVENT_TYPES or _reached_limit():
                                return
                except (RedisError, AttributeError) as exc:
                    reconnect_attempts += 1
                    logger.warning(
                        "Redis Pub/Sub resubscribe failed for SSE stream",
                        extra={
                            "order_id": str(order_id),
                            "attempt": reconnect_attempts,
                            "error_type": type(exc).__name__,
                        },
                    )
                    yield "retry: 3000\n\n"
                    if reconnect_attempts >= MAX_RECONNECT_ATTEMPTS:
                        yield format_sse_comment("redis_unavailable")
                        return
                    await asyncio.sleep(0.5)
                    continue

            try:
                message = await asyncio.to_thread(
                    pubsub.get_message,
                    ignore_subscribe_messages=True,
                    timeout=0.5,
                )
            except (RedisError, AttributeError) as exc:
                logger.warning(
                    "Redis Pub/Sub connection dropped during SSE stream",
                    extra={"order_id": str(order_id), "error_type": type(exc).__name__},
                )
                await asyncio.to_thread(_safe_close_pubsub, pubsub, channel)
                pubsub = None
                yield "retry: 3000\n\n"
                continue

            if message and message.get("type") == "message":
                raw_data = message.get("data")
                try:
                    env = json.loads(raw_data) if isinstance(raw_data, str) else raw_data
                except (TypeError, ValueError):
                    continue
                if not isinstance(env, dict):
                    continue
                eid = str(env.get("event_id") or env.get("id") or "")
                if not _remember_event_id(seen_event_ids, eid):
                    continue
                if env.get("id"):
                    last_stream_id = str(env["id"])

                event_type = str(env.get("event_type", "order_status_updated"))
                yield format_sse_event(
                    event_type=event_type,
                    data=env,
                    event_id=env.get("id"),
                )
                emitted += 1
                last_activity = time.monotonic()

                if event_type in TERMINAL_EVENT_TYPES or _reached_limit():
                    return
                continue

            if (time.monotonic() - last_activity) >= hb_interval:
                yield format_sse_comment("heartbeat")
                last_activity = time.monotonic()
    except asyncio.CancelledError:
        logger.info("SSE tracking stream cancelled", extra={"order_id": str(order_id)})
        raise
    finally:
        await asyncio.to_thread(_safe_close_pubsub, pubsub, channel)
