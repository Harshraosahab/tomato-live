"""Redis GEO location tracking, presence separation, compensation, and stale detection."""

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config.settings import Settings
from app.core.exceptions import (
    AppException,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.logging import get_logger
from app.models.enums import AccountStatus, RiderAvailability, UserRole
from app.models.mixins import utc_now
from app.models.rider import RiderLocation, RiderProfile
from app.models.user import User
from app.schemas.rider import (
    NearbyRiderResult,
    RiderLocationUpdateRequest,
    RiderLocationUpdateResponse,
    RiderMeResponse,
    RiderProfileResponse,
)

logger = get_logger(__name__)

# Consistent Redis key strategy shared across workers and future dispatch services.
RIDER_GEO_KEY = "riders:geo"
RIDER_LAST_SEEN_KEY = "riders:last_seen"
RIDER_LOCATION_META_PREFIX = "rider:location:"
RIDER_META_TTL_SECONDS = 3600


def _meta_key(rider_id: str) -> str:
    return f"{RIDER_LOCATION_META_PREFIX}{rider_id}"


def _resolve_now(now: datetime | None) -> datetime:
    if now is None:
        return utc_now()
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _is_fresh(
    last_seen_ts: float | None,
    now_ts: float,
    stale_after_seconds: int,
) -> tuple[bool, float | None]:
    if last_seen_ts is None:
        return False, None
    age = max(0.0, now_ts - last_seen_ts)
    return age <= stale_after_seconds, round(age, 3)


def resolve_authorized_rider_profile(
    db: Session,
    *,
    rider_id_param: uuid.UUID,
    actor: User,
) -> RiderProfile:
    """Resolve target RiderProfile and enforce strict ownership.

    Accepts either `RiderProfile.id` or `RiderProfile.user_id` as `rider_id_param`.
    A rider may only update their own profile; admins may update any existing rider.
    """
    if actor.role not in (UserRole.RIDER, UserRole.ADMIN):
        raise ForbiddenError("Only riders and admins may update rider locations.")

    profile = db.scalar(
        select(RiderProfile).where(
            (RiderProfile.id == rider_id_param) | (RiderProfile.user_id == rider_id_param)
        )
    )

    if actor.role == UserRole.RIDER:
        if profile is None or profile.user_id != actor.id:
            raise ForbiddenError("You can only update your own rider location.")
        return profile

    if profile is None:
        raise NotFoundError("Rider profile not found.")
    return profile


def _parse_ts(raw_ts: Any) -> float | None:
    if raw_ts is None:
        return None
    try:
        return float(raw_ts)
    except (TypeError, ValueError):
        return None


def _snapshot_redis_state(redis: Redis, rider_id: str) -> dict[str, Any]:
    """Capture existing Redis presence/location state for compensation if DB write fails."""
    meta_key = _meta_key(rider_id)
    geo_pos = redis.geopos(RIDER_GEO_KEY, rider_id)
    last_seen = redis.hget(RIDER_LAST_SEEN_KEY, rider_id)
    meta = redis.hgetall(meta_key)
    meta_ttl: int | None = None
    if meta:
        raw_ttl = redis.ttl(meta_key)
        if isinstance(raw_ttl, int) and raw_ttl > 0:
            meta_ttl = raw_ttl
    return {
        "geo_pos": geo_pos[0] if geo_pos and geo_pos[0] is not None else None,
        "last_seen": last_seen,
        "meta": meta or {},
        "meta_ttl": meta_ttl,
    }


def _compensate_redis_state(
    redis: Redis,
    rider_id: str,
    snapshot: dict[str, Any],
    *,
    expected_last_seen_ts: str,
) -> str:
    """Restore previous Redis state (or remove newly created entries) after DB failure.

    Uses an optimistic timestamp guard so a slow failing ping cannot overwrite a newer
    GPS ping that already succeeded. Returns one of:
    - "restored": Redis was reverted to the prior snapshot.
    - "superseded": Skipped rollback because a newer ping already updated Redis.
    - "failed": Redis compensation itself failed; drift logged for reconciliation.

    Limitation: Without a server-side Lua script/2PC, a narrow race window remains
    between the timestamp check and pipeline execute, and simultaneous Redis+DB faults
    can leave temporary drift until the next valid ping or stale-rider sweep.
    """
    meta_key = _meta_key(rider_id)
    try:
        current_last_seen = redis.hget(RIDER_LAST_SEEN_KEY, rider_id)
        if current_last_seen is not None and str(current_last_seen) != expected_last_seen_ts:
            logger.warning(
                "Skipped Redis compensation because a newer ping superseded this write",
                extra={
                    "rider_id": rider_id,
                    "compensation_status": "superseded",
                },
            )
            return "superseded"

        pipe = redis.pipeline(transaction=True)
        prev_geo = snapshot.get("geo_pos")
        if prev_geo is not None:
            pipe.geoadd(RIDER_GEO_KEY, (float(prev_geo[0]), float(prev_geo[1]), rider_id))
        else:
            pipe.zrem(RIDER_GEO_KEY, rider_id)

        prev_last_seen = snapshot.get("last_seen")
        if prev_last_seen is not None:
            pipe.hset(RIDER_LAST_SEEN_KEY, rider_id, str(prev_last_seen))
        else:
            pipe.hdel(RIDER_LAST_SEEN_KEY, rider_id)

        pipe.delete(meta_key)
        prev_meta = snapshot.get("meta")
        if prev_meta:
            pipe.hset(meta_key, mapping=prev_meta)
            restore_ttl = snapshot.get("meta_ttl")
            pipe.expire(
                meta_key,
                restore_ttl if isinstance(restore_ttl, int) and restore_ttl > 0 else RIDER_META_TTL_SECONDS,
            )

        pipe.execute()
        return "restored"
    except RedisError as comp_exc:
        logger.error(
            "Redis compensation failed after PostgreSQL write error",
            extra={
                "rider_id": rider_id,
                "error_type": type(comp_exc).__name__,
                "compensation_failed": True,
                "compensation_status": "failed",
            },
        )
        return "failed"


def _store_location_in_redis(
    redis: Redis,
    *,
    rider_id: str,
    lat: float,
    lng: float,
    accuracy: float | None,
    heading: float | None,
    speed: float | None,
    recorded_at: datetime,
) -> None:
    """Atomically update GEO index, last-seen hash, and latest telemetry metadata."""
    ts = recorded_at.timestamp()
    meta_mapping: dict[str, str] = {
        "rider_id": rider_id,
        "lat": str(lat),
        "lng": str(lng),
        "recorded_at": recorded_at.isoformat(),
        "last_seen_ts": str(ts),
    }
    if accuracy is not None:
        meta_mapping["accuracy"] = str(accuracy)
    if heading is not None:
        meta_mapping["heading"] = str(heading)
    if speed is not None:
        meta_mapping["speed"] = str(speed)

    meta_key = _meta_key(rider_id)
    pipe = redis.pipeline(transaction=True)
    # CRITICAL: Redis GEOADD expects (longitude, latitude, member) order.
    pipe.geoadd(RIDER_GEO_KEY, (lng, lat, rider_id))
    pipe.hset(RIDER_LAST_SEEN_KEY, rider_id, str(ts))
    pipe.delete(meta_key)
    pipe.hset(meta_key, mapping=meta_mapping)
    pipe.expire(meta_key, RIDER_META_TTL_SECONDS)
    pipe.execute()


def record_rider_location(
    db: Session,
    redis: Redis,
    *,
    rider_profile: RiderProfile,
    target_user: User,
    payload: RiderLocationUpdateRequest,
    settings: Settings,
    now: datetime | None = None,
) -> RiderLocationUpdateResponse:
    """Store a GPS ping in Redis GEO + PostgreSQL RiderLocation with compensation on DB failure.

    Presence vs. availability semantics:
    - A valid GPS ping ALWAYS refreshes presence to ONLINE (`is_online=True`,
      `presence_status="online"`, `location_fresh=True`).
    - Explicit delivery availability (`AVAILABLE`, `BUSY`, `OFFLINE`) is NEVER
      modified by a GPS ping.
    """
    if target_user.account_status != AccountStatus.ACTIVE:
        raise ForbiddenError(
            "Cannot record location for an inactive or suspended rider account."
        )

    recorded_at = _resolve_now(now)
    rider_id_str = str(rider_profile.id)

    # 1. Snapshot prior Redis state and apply new GPS ping atomically.
    try:
        prev_snapshot = _snapshot_redis_state(redis, rider_id_str)
        _store_location_in_redis(
            redis,
            rider_id=rider_id_str,
            lat=payload.lat,
            lng=payload.lng,
            accuracy=payload.accuracy,
            heading=payload.heading,
            speed=payload.speed,
            recorded_at=recorded_at,
        )
    except RedisError as exc:
        logger.error(
            "Failed to store rider location in Redis",
            extra={"rider_id": rider_id_str, "error_type": type(exc).__name__},
        )
        raise AppException(
            message="Location tracking service is temporarily unavailable.",
            code="SERVICE_UNAVAILABLE",
            status_code=503,
        ) from exc

    # 2. Persist location history in PostgreSQL; compensate Redis if DB write fails.
    try:
        location_row = RiderLocation(
            rider_id=rider_profile.id,
            latitude=Decimal(str(round(payload.lat, 6))),
            longitude=Decimal(str(round(payload.lng, 6))),
            recorded_at=recorded_at,
        )
        db.add(location_row)
        db.commit()
    except (SQLAlchemyError, Exception) as exc:
        db.rollback()
        comp_status = _compensate_redis_state(
            redis,
            rider_id_str,
            prev_snapshot,
            expected_last_seen_ts=str(recorded_at.timestamp()),
        )
        logger.error(
            "Failed to persist rider location in PostgreSQL",
            extra={
                "rider_id": rider_id_str,
                "error_type": type(exc).__name__,
                "redis_compensated": comp_status == "restored",
                "redis_compensation_status": comp_status,
            },
        )
        raise AppException(
            message="Failed to persist rider location update; please retry.",
            code="SERVICE_UNAVAILABLE",
            status_code=503,
        ) from exc

    # Part 9: Best-effort post-commit tracking events for THIS rider's active orders only.
    # Suppresses redundant broadcasts when GPS coordinates are unchanged.
    try:
        from sqlalchemy.orm import selectinload

        from app.models.enums import OrderStatus
        from app.models.order import Order
        from app.services.eta_service import calculate_order_eta
        from app.services.tracking_event_service import (
            publish_tracking_event,
            should_publish_rider_location,
        )

        if should_publish_rider_location(
            redis,
            rider_id=rider_profile.id,
            lat=payload.lat,
            lng=payload.lng,
            settings=settings,
        ):
            active_orders = db.scalars(
                select(Order)
                .where(
                    Order.assigned_rider_id == rider_profile.id,
                    Order.order_status.in_(
                        (
                            OrderStatus.ASSIGNED,
                            OrderStatus.PICKED_UP,
                            OrderStatus.IN_TRANSIT,
                        )
                    ),
                )
                .options(selectinload(Order.restaurant))
            ).all()

            location_payload = {
                "rider_id": rider_id_str,
                "lat": payload.lat,
                "lng": payload.lng,
                "accuracy": payload.accuracy,
                "heading": payload.heading,
                "speed": payload.speed,
                "recorded_at": recorded_at.isoformat(),
                "last_seen_at": recorded_at.isoformat(),
                "location_fresh": True,
                "is_stale": False,
                "presence_status": "online",
            }
            for order in active_orders:
                publish_tracking_event(
                    redis,
                    order_id=order.id,
                    event_type="rider_location_updated",
                    payload=location_payload,
                    settings=settings,
                    now=recorded_at,
                )
                eta = calculate_order_eta(
                    order, location_payload, settings=settings, now=recorded_at
                )
                if eta is not None:
                    publish_tracking_event(
                        redis,
                        order_id=order.id,
                        event_type="eta_updated",
                        payload={"order_id": str(order.id), "eta": eta},
                        settings=settings,
                        now=recorded_at,
                    )
    except Exception as exc:
        logger.warning(
            "Unable to publish rider tracking update after location commit",
            extra={"rider_id": rider_id_str, "error_type": type(exc).__name__},
        )

    # Presence is derived strictly from the fresh GPS timestamp (ONLINE),
    # completely independent of explicit delivery availability (AVAILABLE / BUSY / OFFLINE).
    return RiderLocationUpdateResponse(
        rider_id=rider_profile.id,
        user_id=rider_profile.user_id,
        lat=payload.lat,
        lng=payload.lng,
        accuracy=payload.accuracy,
        heading=payload.heading,
        speed=payload.speed,
        recorded_at=recorded_at,
        last_seen_at=recorded_at,
        availability_status=rider_profile.availability_status,
        presence_status="online",
        location_fresh=True,
        is_online=True,
        stale_after_seconds=settings.rider_stale_after_seconds,
    )


def get_rider_latest_location(
    redis: Redis,
    rider_id: uuid.UUID | str,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Retrieve a rider's latest location and GPS presence status from Redis."""
    rid = str(rider_id)
    now_dt = _resolve_now(now)
    now_ts = now_dt.timestamp()

    try:
        meta = redis.hgetall(_meta_key(rid))
        raw_last_seen = redis.hget(RIDER_LAST_SEEN_KEY, rid)
        geo_pos = redis.geopos(RIDER_GEO_KEY, rid)
    except RedisError as exc:
        logger.error(
            "Failed to read rider location from Redis",
            extra={"rider_id": rid, "error_type": type(exc).__name__},
        )
        raise AppException(
            message="Location tracking service is temporarily unavailable.",
            code="SERVICE_UNAVAILABLE",
            status_code=503,
        ) from exc

    if not meta and raw_last_seen is None and (not geo_pos or geo_pos[0] is None):
        return None

    last_seen_ts = float(raw_last_seen) if raw_last_seen is not None else None
    if last_seen_ts is None and meta.get("last_seen_ts"):
        last_seen_ts = float(meta["last_seen_ts"])

    fresh, age_seconds = _is_fresh(
        last_seen_ts, now_ts, settings.rider_stale_after_seconds
    )
    last_seen_at = (
        datetime.fromtimestamp(last_seen_ts, tz=timezone.utc)
        if last_seen_ts is not None
        else None
    )

    lat: float | None = float(meta["lat"]) if "lat" in meta else None
    lng: float | None = float(meta["lng"]) if "lng" in meta else None
    if (lat is None or lng is None) and geo_pos and geo_pos[0] is not None:
        lng, lat = float(geo_pos[0][0]), float(geo_pos[0][1])

    return {
        "rider_id": rid,
        "lat": lat,
        "lng": lng,
        "accuracy": float(meta["accuracy"]) if "accuracy" in meta else None,
        "heading": float(meta["heading"]) if "heading" in meta else None,
        "speed": float(meta["speed"]) if "speed" in meta else None,
        "recorded_at": meta.get("recorded_at"),
        "last_seen_at": last_seen_at.isoformat() if last_seen_at else None,
        "age_seconds": age_seconds,
        "is_stale": not fresh,
        "location_fresh": fresh,
        "presence_status": "online" if fresh else "offline",
    }


def find_nearby_riders(
    redis: Redis,
    *,
    lat: float,
    lng: float,
    radius_km: float,
    count: int = 10,
    include_stale: bool = False,
    settings: Settings,
    now: datetime | None = None,
) -> list[NearbyRiderResult]:
    """Search Redis GEO for riders within `radius_km` sorted nearest-first."""
    now_ts = _resolve_now(now).timestamp()

    try:
        matches = redis.geosearch(
            RIDER_GEO_KEY,
            longitude=lng,
            latitude=lat,
            radius=radius_km,
            unit="km",
            withdist=True,
            withcoord=True,
            sort="ASC",
            count=count,
        )
        if not matches:
            return []
        rider_ids = [str(m[0]) for m in matches]
        last_seen_values = redis.hmget(RIDER_LAST_SEEN_KEY, rider_ids)
    except RedisError as exc:
        logger.error(
            "Nearby rider GEO search failed",
            extra={"error_type": type(exc).__name__},
        )
        raise AppException(
            message="Location tracking service is temporarily unavailable.",
            code="SERVICE_UNAVAILABLE",
            status_code=503,
        ) from exc

    results: list[NearbyRiderResult] = []
    for match, raw_ts in zip(matches, last_seen_values):
        rid = str(match[0])
        distance_km = round(float(match[1]), 4)
        coord_lng, coord_lat = float(match[2][0]), float(match[2][1])

        last_seen_ts = float(raw_ts) if raw_ts is not None else None
        fresh, age_seconds = _is_fresh(
            last_seen_ts, now_ts, settings.rider_stale_after_seconds
        )
        if not include_stale and not fresh:
            continue

        last_seen_at = (
            datetime.fromtimestamp(last_seen_ts, tz=timezone.utc)
            if last_seen_ts is not None
            else None
        )
        results.append(
            NearbyRiderResult(
                rider_id=rid,
                lat=coord_lat,
                lng=coord_lng,
                distance_km=distance_km,
                last_seen_at=last_seen_at,
                age_seconds=age_seconds,
                is_stale=not fresh,
            )
        )

    return results


def detect_and_mark_stale_riders(
    db: Session,
    redis: Redis,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Identify riders without a GPS ping within `rider_stale_after_seconds` (60s).

    - Removes stale entries from Redis GEO and last-seen hash.
    - Marks `AVAILABLE` riders as `OFFLINE` in PostgreSQL so stale riders aren't offered work.
    - Never downgrades `BUSY` riders mid-delivery.
    - Safe across restarts and multiple workers (zero in-memory timers).
    """
    now_dt = _resolve_now(now)
    now_ts = now_dt.timestamp()
    threshold = settings.rider_stale_after_seconds

    try:
        all_last_seen = redis.hgetall(RIDER_LAST_SEEN_KEY)
        all_geo_members = redis.zrange(RIDER_GEO_KEY, 0, -1)
    except RedisError as exc:
        logger.error(
            "Failed reading rider last-seen timestamps from Redis",
            extra={"error_type": type(exc).__name__},
        )
        raise AppException(
            message="Location tracking service is temporarily unavailable.",
            code="SERVICE_UNAVAILABLE",
            status_code=503,
        ) from exc

    stale_ids: set[str] = set()
    for rid, raw_ts in all_last_seen.items():
        fresh, _ = _is_fresh(_parse_ts(raw_ts), now_ts, threshold)
        if not fresh:
            stale_ids.add(str(rid))

    # Clean up orphan GEO members missing from `riders:last_seen`.
    for member in all_geo_members:
        mid = str(member)
        if mid not in all_last_seen:
            stale_ids.add(mid)

    # Inspect DB riders currently marked AVAILABLE with no active orders in case Redis restarted.
    available_riders = db.scalars(
        select(RiderProfile).where(
            RiderProfile.availability_status == RiderAvailability.AVAILABLE,
            RiderProfile.current_active_order_count == 0,
        )
    ).all()

    marked_offline: list[str] = []
    for rider in available_riders:
        rid = str(rider.id)
        last_seen_ts = _parse_ts(all_last_seen.get(rid))
        fresh, _ = _is_fresh(last_seen_ts, now_ts, threshold)
        if not fresh:
            rider.availability_status = RiderAvailability.OFFLINE
            rider.updated_at = now_dt
            marked_offline.append(rid)
            stale_ids.add(rid)

    if marked_offline:
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            raise

    removed_from_geo: list[str] = []
    if stale_ids:
        try:
            pipe = redis.pipeline(transaction=True)
            for rid in stale_ids:
                pipe.zrem(RIDER_GEO_KEY, rid)
                pipe.hdel(RIDER_LAST_SEEN_KEY, rid)
            pipe.execute()
            removed_from_geo = sorted(stale_ids)
        except RedisError as exc:
            logger.error(
                "Failed cleaning stale riders from Redis GEO",
                extra={"error_type": type(exc).__name__, "count": len(stale_ids)},
            )

    return {
        "checked_at": now_dt.isoformat(),
        "stale_after_seconds": threshold,
        "marked_offline": marked_offline,
        "removed_from_geo": removed_from_geo,
    }


def get_rider_me_status(
    db: Session,
    redis: Redis,
    *,
    rider_user: User,
    settings: Settings,
    now: datetime | None = None,
) -> RiderMeResponse:
    """Return rider profile with separate GPS presence and delivery availability."""
    profile = db.scalar(select(RiderProfile).where(RiderProfile.user_id == rider_user.id))
    if profile is None:
        raise NotFoundError("Rider profile not found.")

    latest = None
    location_fresh = False
    last_seen_at = None

    try:
        latest = get_rider_latest_location(redis, profile.id, settings=settings, now=now)
        if latest is not None:
            location_fresh = bool(latest["location_fresh"])
            if latest["last_seen_at"]:
                last_seen_at = datetime.fromisoformat(latest["last_seen_at"])
    except AppException:
        latest = None
        location_fresh = False

    # Presence is derived strictly from GPS last-seen freshness (independent of availability).
    return RiderMeResponse(
        profile=RiderProfileResponse.model_validate(profile),
        presence_status="online" if location_fresh else "offline",
        location_fresh=location_fresh,
        is_online=location_fresh,
        last_seen_at=last_seen_at,
        latest_location=latest,
        stale_after_seconds=settings.rider_stale_after_seconds,
    )


def update_rider_availability(
    db: Session,
    *,
    rider_user: User,
    new_status: RiderAvailability,
) -> RiderProfileResponse:
    """Allow a rider to explicitly toggle AVAILABLE or OFFLINE when not BUSY."""
    profile = db.scalar(select(RiderProfile).where(RiderProfile.user_id == rider_user.id))
    if profile is None:
        raise NotFoundError("Rider profile not found.")

    if profile.availability_status == RiderAvailability.BUSY:
        raise ConflictError("Cannot change availability while carrying an active order.")

    profile.availability_status = new_status
    profile.updated_at = utc_now()
    db.commit()
    db.refresh(profile)
    return RiderProfileResponse.model_validate(profile)
