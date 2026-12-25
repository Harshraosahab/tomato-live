"""Part 7 rider selection, offer lifecycle, 30-second expiry, and dispatch processing."""

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import case, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.config.settings import Settings
from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.database.tx import is_postgresql, run_with_tx_retry
from app.models.dispatch import DispatchOffer
from app.models.enums import (
    AccountStatus,
    DispatchOfferStatus,
    OrderStatus,
    PaymentStatus,
    RiderAvailability,
)
from app.models.mixins import utc_now
from app.models.order import Order, OrderStatusHistory
from app.models.payment import Payment
from app.models.rider import RiderProfile
from app.schemas.dispatch import (
    OfferActionResponse,
    RiderOfferItem,
    RiderOffersListResponse,
)
from app.services.dispatch_outbox_service import (
    TRACKING_OUTBOX_AGGREGATE_TYPE,
    enqueue_outbox_event,
    publish_committed_tracking_event,
)
from app.services.eta_service import calculate_order_eta
from app.services.order_state_machine import to_external_status
from app.services.rider_location_service import (
    find_nearby_riders,
    get_rider_latest_location,
)
from app.services.tracking_event_service import publish_tracking_event

logger = get_logger(__name__)

TWO_PLACES = Decimal("0.01")
EVENT_DEDUP_PREFIX = "dispatch:processed_events:"


def _event_dedup_key(event_id: str) -> str:
    return f"{EVENT_DEDUP_PREFIX}{event_id}"


def _is_event_processed(redis: Redis | None, event_id: str | None) -> bool:
    """Return True if `event_id` was already processed (best-effort Redis dedup)."""
    if redis is None or not event_id:
        return False
    try:
        return bool(redis.get(_event_dedup_key(event_id)))
    except (RedisError, AttributeError) as exc:
        logger.warning(
            "Unable to read dispatch event dedup marker from Redis",
            extra={"event_id": event_id, "error_type": type(exc).__name__},
        )
        return False


def _mark_event_processed(
    redis: Redis | None,
    event_id: str | None,
    settings: Settings,
) -> None:
    """Record processed `event_id` with bounded TTL for at-least-once consumer safety."""
    if redis is None or not event_id:
        return
    try:
        redis.set(_event_dedup_key(event_id), "1", ex=settings.dispatch_event_dedup_ttl_seconds)
    except (RedisError, AttributeError):
        logger.warning(
            "Unable to write dispatch event dedup marker in Redis",
            extra={"event_id": event_id},
        )


def _resolve_now(now: datetime | None) -> datetime:
    if now is None:
        return utc_now()
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _as_utc(dt: datetime) -> datetime:
    """Normalize DB timestamps read from either PostgreSQL (tz-aware) or SQLite (naive)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_order_dispatch_eligible(db: Session, order: Order) -> tuple[bool, str]:
    """Verify an order is READY_FOR_PICKUP, unassigned, and backed by verified payment."""
    if order.order_status != OrderStatus.READY_FOR_PICKUP:
        return False, f"order_status_is_{order.order_status.value}"
    if order.assigned_rider_id is not None:
        return False, "order_already_assigned"
    paid_id = db.scalar(
        select(Payment.id).where(
            Payment.order_id == order.id,
            Payment.payment_status == PaymentStatus.SUCCESSFUL,
        )
    )
    if paid_id is None:
        return False, "payment_not_successful"
    return True, "eligible"


def select_next_eligible_rider(
    db: Session,
    redis: Redis,
    *,
    order: Order,
    settings: Settings,
    now: datetime | None = None,
) -> tuple[RiderProfile, float] | None:
    """Select the nearest eligible rider using Part 6 Redis GEO (`find_nearby_riders`).

    Eligibility filters (all enforced authoritatively):
    - GPS presence is fresh/ONLINE within `rider_stale_after_seconds` (60s).
    - `RiderProfile` exists with `availability_status == AVAILABLE`.
    - `User.account_status == ACTIVE`.
    - `current_active_order_count < max_order_capacity` (never BUSY / over capacity).
    - Has NOT already received a `PENDING`, `REJECTED`, `EXPIRED`, or `ACCEPTED` offer
      for this order in the current dispatch cycle.
    """
    if order.restaurant is None:
        return None

    now_dt = _resolve_now(now)
    nearby = find_nearby_riders(
        redis,
        lat=float(order.restaurant.latitude),
        lng=float(order.restaurant.longitude),
        radius_km=settings.dispatch_search_radius_km,
        count=settings.dispatch_max_candidates,
        include_stale=False,
        settings=settings,
        now=now_dt,
    )
    if not nearby:
        return None

    candidate_uuids: list[uuid.UUID] = []
    distance_by_id: dict[uuid.UUID, float] = {}
    for entry in nearby:
        if entry.is_stale:
            continue
        try:
            rid = uuid.UUID(entry.rider_id)
        except (TypeError, ValueError):
            continue
        candidate_uuids.append(rid)
        distance_by_id[rid] = entry.distance_km

    if not candidate_uuids:
        return None

    excluded_rider_ids = set(
        db.scalars(
            select(DispatchOffer.rider_id).where(
                DispatchOffer.order_id == order.id,
                DispatchOffer.offer_status.in_(
                    (
                        DispatchOfferStatus.PENDING,
                        DispatchOfferStatus.REJECTED,
                        DispatchOfferStatus.EXPIRED,
                        DispatchOfferStatus.ACCEPTED,
                    )
                ),
            )
        ).all()
    )

    profiles = db.scalars(
        select(RiderProfile)
        .where(RiderProfile.id.in_(candidate_uuids))
        .options(selectinload(RiderProfile.user))
    ).all()
    profile_by_id = {p.id: p for p in profiles}

    # Iterate strictly in nearest-first Redis GEO order.
    for rid in candidate_uuids:
        if rid in excluded_rider_ids:
            continue
        profile = profile_by_id.get(rid)
        if profile is None or profile.user is None:
            continue
        if profile.user.account_status != AccountStatus.ACTIVE:
            continue
        if profile.availability_status != RiderAvailability.AVAILABLE:
            continue
        if profile.current_active_order_count >= profile.max_order_capacity:
            continue
        return profile, distance_by_id[rid]

    return None


def _lock_order(db: Session, order_id: uuid.UUID, *, with_restaurant: bool = False) -> Order | None:
    """Lock an Order row (step 1 of canonical lock order: Order -> DispatchOffer -> RiderProfile)."""
    stmt = select(Order).where(Order.id == order_id)
    if with_restaurant:
        stmt = stmt.options(selectinload(Order.restaurant))
    if is_postgresql(db):
        stmt = stmt.with_for_update()
    return db.scalar(stmt.execution_options(populate_existing=True))


def _lock_offer(db: Session, offer_id: uuid.UUID) -> DispatchOffer | None:
    """Lock a DispatchOffer row (step 2 of canonical lock order: Order -> DispatchOffer -> RiderProfile)."""
    stmt = select(DispatchOffer).where(DispatchOffer.id == offer_id)
    if is_postgresql(db):
        stmt = stmt.with_for_update()
    return db.scalar(stmt.execution_options(populate_existing=True))


def _lock_rider(db: Session, rider_id: uuid.UUID) -> RiderProfile | None:
    """Lock a RiderProfile row (step 3 of canonical lock order: Order -> DispatchOffer -> RiderProfile)."""
    stmt = (
        select(RiderProfile)
        .where(RiderProfile.id == rider_id)
        .options(selectinload(RiderProfile.user))
    )
    if is_postgresql(db):
        stmt = stmt.with_for_update()
    return db.scalar(stmt.execution_options(populate_existing=True))


def _ordered_candidate_ids(
    redis: Redis,
    *,
    restaurant_lat: float,
    restaurant_lng: float,
    settings: Settings,
    now_dt: datetime,
) -> list[tuple[uuid.UUID, float]]:
    """Query Part 6 Redis GEO outside any DB lock and return nearest-first (rider_id, distance_km)."""
    nearby = find_nearby_riders(
        redis,
        lat=restaurant_lat,
        lng=restaurant_lng,
        radius_km=settings.dispatch_search_radius_km,
        count=settings.dispatch_max_candidates,
        include_stale=False,
        settings=settings,
        now=now_dt,
    )
    candidates: list[tuple[uuid.UUID, float]] = []
    for entry in nearby:
        if entry.is_stale:
            continue
        try:
            rid = uuid.UUID(entry.rider_id)
        except (TypeError, ValueError):
            continue
        candidates.append((rid, entry.distance_km))
    return candidates


def process_dispatch_job(
    db: Session,
    redis: Redis,
    *,
    job: dict[str, str],
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Consume a dispatch job safely across multiple workers with NO Redis I/O under DB locks.

    Three-phase pattern:
    1. Short locked tx: verify eligibility, expire overdue pending offers, read restaurant coords.
    2. Unlocked Redis GEO lookup (`find_nearby_riders`).
    3. Short locked tx (Order -> DispatchOffer -> RiderProfile): re-verify eligibility, no
       active pending offer, and lock the first still-eligible candidate before inserting.
    Partial unique index `uq_dispatch_offers_one_pending_per_order` provides the DB backstop.
    """
    now_dt = _resolve_now(now)
    event_id = job.get("event_id") or None
    raw_order_id = job.get("order_id", "")

    if _is_event_processed(redis, event_id):
        logger.info(
            "Skipping duplicate dispatch event already processed",
            extra={"event_id": event_id, "order_id": raw_order_id},
        )
        return {"outcome": "duplicate_event", "order_id": raw_order_id, "event_id": event_id}

    try:
        order_id = uuid.UUID(raw_order_id)
    except (TypeError, ValueError):
        logger.warning(
            "Discarding dispatch job with invalid order_id",
            extra={"raw_order_id": raw_order_id, "event_id": event_id},
        )
        return {"outcome": "invalid_payload", "order_id": raw_order_id}

    # --- Phase 1: short locked check & overdue offer cleanup (released before Redis) ---
    def _phase1() -> tuple[str, dict[str, Any]]:
        order = _lock_order(db, order_id, with_restaurant=True)
        if order is None:
            db.commit()
            return "order_not_found", {"outcome": "order_not_found", "order_id": str(order_id)}

        eligible, reason = _is_order_dispatch_eligible(db, order)
        if not eligible:
            db.commit()
            return "ineligible_order", {
                "outcome": "ineligible_order",
                "order_id": str(order_id),
                "reason": reason,
            }

        pending_stmt = (
            select(DispatchOffer)
            .where(
                DispatchOffer.order_id == order.id,
                DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
            )
            .order_by(DispatchOffer.id.asc())
        )
        if is_postgresql(db):
            pending_stmt = pending_stmt.with_for_update()
        existing_pending = db.scalars(pending_stmt.execution_options(populate_existing=True)).all()
        for pending in existing_pending:
            if _as_utc(pending.expires_at) <= now_dt:
                pending.offer_status = DispatchOfferStatus.EXPIRED
            else:
                db.commit()
                return "offer_already_pending", {
                    "outcome": "offer_already_pending",
                    "order_id": str(order.id),
                    "offer_id": str(pending.id),
                    "rider_id": str(pending.rider_id),
                }

        if order.restaurant is None:
            db.commit()
            return "no_eligible_rider", {"outcome": "no_eligible_rider", "order_id": str(order.id)}

        rest_lat = float(order.restaurant.latitude)
        rest_lng = float(order.restaurant.longitude)
        db.commit()
        return "ready", {"lat": rest_lat, "lng": rest_lng}

    phase1_status, phase1_data = run_with_tx_retry(
        db, _phase1, operation_name="dispatch_phase1"
    )
    if phase1_status != "ready":
        if phase1_status == "order_not_found":
            logger.warning(
                "Dispatch job references missing order",
                extra={"order_id": str(order_id), "event_id": event_id},
            )
        elif phase1_status == "ineligible_order":
            logger.info(
                "Skipping dispatch for ineligible order",
                extra={
                    "order_id": str(order_id),
                    "reason": phase1_data.get("reason"),
                    "event_id": event_id,
                },
            )
        _mark_event_processed(redis, event_id, settings)
        return phase1_data

    # --- Part 11: Optional smart order batching (falls back seamlessly to single-order dispatch) ---
    if settings.batching_enabled:
        from app.services.batch_service import try_create_and_assign_batch

        batch_result = try_create_and_assign_batch(
            db,
            redis,
            trigger_order_id=order_id,
            settings=settings,
            now=now_dt,
        )
        if batch_result is not None:
            _mark_event_processed(redis, event_id, settings)
            return batch_result

    # --- Phase 2: unlocked Redis GEO candidate search ---
    candidates = _ordered_candidate_ids(
        redis,
        restaurant_lat=phase1_data["lat"],
        restaurant_lng=phase1_data["lng"],
        settings=settings,
        now_dt=now_dt,
    )
    if not candidates:
        logger.warning(
            "No eligible rider found for order; order remains ready_for_pickup pending dispatch",
            extra={
                "order_id": str(order_id),
                "event_id": event_id,
                "radius_km": settings.dispatch_search_radius_km,
            },
        )
        _mark_event_processed(redis, event_id, settings)
        return {"outcome": "no_eligible_rider", "order_id": str(order_id)}

    # --- Phase 3: short locked assignment of at most one pending offer ---
    def _phase3() -> dict[str, Any]:
        order = _lock_order(db, order_id)
        if order is None:
            db.commit()
            return {"outcome": "order_not_found", "order_id": str(order_id)}

        eligible, reason = _is_order_dispatch_eligible(db, order)
        if not eligible:
            db.commit()
            return {
                "outcome": "ineligible_order",
                "order_id": str(order_id),
                "reason": reason,
            }

        pending_stmt = (
            select(DispatchOffer)
            .where(
                DispatchOffer.order_id == order.id,
                DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
            )
            .order_by(DispatchOffer.id.asc())
        )
        if is_postgresql(db):
            pending_stmt = pending_stmt.with_for_update()
        active_pending = db.scalars(pending_stmt.execution_options(populate_existing=True)).all()
        for pending in active_pending:
            if _as_utc(pending.expires_at) <= now_dt:
                pending.offer_status = DispatchOfferStatus.EXPIRED
            else:
                db.commit()
                return {
                    "outcome": "offer_already_pending",
                    "order_id": str(order.id),
                    "offer_id": str(pending.id),
                    "rider_id": str(pending.rider_id),
                }

        excluded_rider_ids = set(
            db.scalars(
                select(DispatchOffer.rider_id).where(
                    DispatchOffer.order_id == order.id,
                    DispatchOffer.offer_status.in_(
                        (
                            DispatchOfferStatus.PENDING,
                            DispatchOfferStatus.REJECTED,
                            DispatchOfferStatus.EXPIRED,
                            DispatchOfferStatus.ACCEPTED,
                        )
                    ),
                )
            ).all()
        )

        chosen_profile: RiderProfile | None = None
        chosen_distance: float | None = None
        for candidate_id, distance_km in candidates:
            if candidate_id in excluded_rider_ids:
                continue
            profile = _lock_rider(db, candidate_id)
            if profile is None or profile.user is None:
                continue
            if profile.user.account_status != AccountStatus.ACTIVE:
                continue
            if profile.availability_status != RiderAvailability.AVAILABLE:
                continue
            if profile.current_active_order_count >= profile.max_order_capacity:
                continue
            chosen_profile = profile
            chosen_distance = distance_km
            break

        if chosen_profile is None:
            db.commit()
            return {"outcome": "no_eligible_rider", "order_id": str(order.id)}

        expires_at = now_dt + timedelta(seconds=settings.dispatch_offer_expiry_seconds)
        offer = DispatchOffer(
            order_id=order.id,
            rider_id=chosen_profile.id,
            offer_status=DispatchOfferStatus.PENDING,
            created_at=now_dt,
            expires_at=expires_at,
            accepted_at=None,
        )
        db.add(offer)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            # Partial unique index backstop: another worker created the pending offer first.
            existing = db.scalar(
                select(DispatchOffer).where(
                    DispatchOffer.order_id == order.id,
                    DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
                )
            )
            return {
                "outcome": "offer_already_pending",
                "order_id": str(order.id),
                "offer_id": str(existing.id) if existing else None,
                "rider_id": str(existing.rider_id) if existing else None,
            }

        db.refresh(offer)
        return {
            "outcome": "offer_created",
            "order_id": str(order.id),
            "offer_id": str(offer.id),
            "rider_id": str(chosen_profile.id),
            "distance_km": chosen_distance,
            "expires_at": expires_at.isoformat(),
        }

    result = run_with_tx_retry(db, _phase3, operation_name="dispatch_phase3")
    _mark_event_processed(redis, event_id, settings)

    if result["outcome"] == "offer_created":
        logger.info(
            "Created dispatch offer for rider",
            extra={
                "offer_id": result["offer_id"],
                "order_id": result["order_id"],
                "rider_id": result["rider_id"],
                "distance_km": result["distance_km"],
                "expires_at": result["expires_at"],
                "event_id": event_id,
            },
        )
    elif result["outcome"] == "no_eligible_rider":
        logger.warning(
            "No eligible rider found for order; order remains ready_for_pickup pending dispatch",
            extra={
                "order_id": str(order_id),
                "event_id": event_id,
                "radius_km": settings.dispatch_search_radius_km,
            },
        )
    return result


def expire_overdue_offers(
    db: Session,
    redis: Redis | None = None,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Expire pending offers past `expires_at` using canonical Order -> DispatchOffer locking."""
    del redis  # Redis publication is performed reliably by the outbox publisher.
    now_dt = _resolve_now(now)
    candidate_pairs = db.execute(
        select(DispatchOffer.id, DispatchOffer.order_id)
        .where(
            DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
            DispatchOffer.expires_at <= now_dt,
        )
        .order_by(DispatchOffer.order_id.asc(), DispatchOffer.id.asc())
    ).all()
    db.commit()

    expired_offer_ids: list[str] = []
    reenqueued_order_ids: list[str] = []
    outbox_event_ids: list[str] = []

    for offer_id, order_id in candidate_pairs:
        def _expire_one(oid: uuid.UUID = order_id, fid: uuid.UUID = offer_id) -> tuple[bool, str | None]:
            order = _lock_order(db, oid)
            offer = _lock_offer(db, fid)
            if offer is None or offer.offer_status != DispatchOfferStatus.PENDING:
                db.commit()
                return False, None
            if _as_utc(offer.expires_at) > now_dt:
                db.commit()
                return False, None

            offer.offer_status = DispatchOfferStatus.EXPIRED
            outbox_id: str | None = None
            if order is not None:
                eligible, reason = _is_order_dispatch_eligible(db, order)
                if eligible:
                    outbox_row = enqueue_outbox_event(
                        db,
                        event_type="offer_expired",
                        aggregate_id=order.id,
                        payload={"trigger_offer_id": str(offer.id)},
                        now=now_dt,
                    )
                    outbox_id = outbox_row.event_id
                else:
                    logger.info(
                        "Expired offer for order that is no longer eligible; stopping dispatch",
                        extra={"offer_id": str(offer.id), "order_id": str(order.id), "reason": reason},
                    )
            db.commit()
            return True, outbox_id

        did_expire, outbox_id = run_with_tx_retry(
            db, _expire_one, operation_name="expire_overdue_offer"
        )
        if did_expire:
            expired_offer_ids.append(str(offer_id))
            if outbox_id is not None:
                reenqueued_order_ids.append(str(order_id))
                outbox_event_ids.append(outbox_id)

    return {
        "checked_at": now_dt.isoformat(),
        "expired_count": len(expired_offer_ids),
        "expired_offer_ids": expired_offer_ids,
        "reenqueued_order_ids": reenqueued_order_ids,
        "outbox_event_ids": outbox_event_ids,
        "enqueue_failures": [],
    }


def list_offers_for_rider(
    db: Session,
    *,
    rider_profile: RiderProfile,
    now: datetime | None = None,
    limit: int = 50,
) -> RiderOffersListResponse:
    """List delivery offers belonging strictly to `rider_profile` (pending first)."""
    now_dt = _resolve_now(now)
    priority = case(
        (DispatchOffer.offer_status == DispatchOfferStatus.PENDING, 0),
        (DispatchOffer.offer_status == DispatchOfferStatus.ACCEPTED, 1),
        else_=2,
    )
    rows = db.scalars(
        select(DispatchOffer)
        .where(DispatchOffer.rider_id == rider_profile.id)
        .options(selectinload(DispatchOffer.order).selectinload(Order.restaurant))
        .order_by(priority.asc(), DispatchOffer.created_at.desc())
        .limit(limit)
    ).all()

    items: list[RiderOfferItem] = []
    for offer in rows:
        order = offer.order
        restaurant = order.restaurant if order is not None else None
        if order is None or restaurant is None:
            continue

        created_at = _as_utc(offer.created_at)
        expires_at = _as_utc(offer.expires_at)
        accepted_at = _as_utc(offer.accepted_at) if offer.accepted_at else None

        time_left = max(0, int((expires_at - now_dt).total_seconds()))
        is_overdue_pending = (
            offer.offer_status == DispatchOfferStatus.PENDING and expires_at <= now_dt
        )
        effective_status = (
            DispatchOfferStatus.EXPIRED if is_overdue_pending else offer.offer_status
        )
        is_expired = effective_status == DispatchOfferStatus.EXPIRED

        items.append(
            RiderOfferItem(
                offer_id=offer.id,
                order_id=order.id,
                rider_id=offer.rider_id,
                offer_status=effective_status,
                order_status=order.order_status,
                external_order_status=to_external_status(order.order_status),
                restaurant_id=restaurant.id,
                restaurant_name=restaurant.name,
                pickup_address=restaurant.address,
                pickup_latitude=restaurant.latitude,
                pickup_longitude=restaurant.longitude,
                delivery_address=order.delivery_address,
                delivery_latitude=order.delivery_latitude,
                delivery_longitude=order.delivery_longitude,
                order_total=order.total.quantize(TWO_PLACES),
                created_at=created_at,
                expires_at=expires_at,
                accepted_at=accepted_at,
                remaining_seconds=0 if effective_status != DispatchOfferStatus.PENDING else time_left,
                is_expired=is_expired,
            )
        )

    return RiderOffersListResponse(offers=items)


def accept_rider_offer(
    db: Session,
    *,
    rider_profile: RiderProfile,
    offer_id: uuid.UUID,
    now: datetime | None = None,
    redis: Redis | None = None,
    settings: Settings | None = None,
) -> OfferActionResponse:
    """Concurrency-safe offer acceptance using canonical PostgreSQL row locks.

    Lock acquisition order: Order -> DispatchOffer -> RiderProfile.
    All reads after locking use `populate_existing=True` so PostgreSQL is the sole
    authoritative source of truth (zero reliance on Redis locks).
    """
    now_dt = _resolve_now(now)
    rider_profile_id = rider_profile.id

    # Quick unlocked lookup to verify existence/ownership and obtain order_id for canonical lock order.
    preview = db.execute(
        select(DispatchOffer.order_id, DispatchOffer.rider_id).where(DispatchOffer.id == offer_id)
    ).first()
    if preview is None or preview.rider_id != rider_profile_id:
        raise NotFoundError("Dispatch offer not found.")
    order_id: uuid.UUID = preview.order_id

    def _accept_tx() -> tuple[str, Any, tuple[str, dict[str, Any]] | None]:
        order = _lock_order(db, order_id)
        offer = _lock_offer(db, offer_id)
        if offer is None or offer.rider_id != rider_profile_id:
            db.rollback()
            raise NotFoundError("Dispatch offer not found.")

        if offer.offer_status != DispatchOfferStatus.PENDING:
            db.commit()
            return "conflict", f"Offer cannot be accepted in status '{offer.offer_status.value}'.", None

        if _as_utc(offer.expires_at) <= now_dt:
            offer.offer_status = DispatchOfferStatus.EXPIRED
            if order is not None and _is_order_dispatch_eligible(db, order)[0]:
                enqueue_outbox_event(
                    db,
                    event_type="offer_expired",
                    aggregate_id=order.id,
                    payload={"trigger_offer_id": str(offer.id)},
                    now=now_dt,
                )
            db.commit()
            return "conflict", "Offer has expired and cannot be accepted.", None

        if order is None:
            db.commit()
            return "conflict", "Associated order is no longer available.", None

        eligible, reason = _is_order_dispatch_eligible(db, order)
        if not eligible:
            offer.offer_status = DispatchOfferStatus.CANCELLED
            db.commit()
            return "conflict", f"Order is no longer eligible for dispatch ({reason}).", None

        locked_rider = _lock_rider(db, rider_profile_id)
        if locked_rider is None or locked_rider.user is None:
            db.rollback()
            return "conflict", "Rider profile is unavailable.", None
        if locked_rider.user.account_status != AccountStatus.ACTIVE:
            db.rollback()
            return "conflict", "Rider account must be ACTIVE to accept an offer.", None
        if locked_rider.availability_status != RiderAvailability.AVAILABLE:
            db.rollback()
            return "conflict", "You must be AVAILABLE to accept a delivery offer.", None
        if locked_rider.current_active_order_count >= locked_rider.max_order_capacity:
            db.rollback()
            return "conflict", "You are already at maximum active order capacity.", None

        new_active_count = int(locked_rider.current_active_order_count) + 1
        new_availability = (
            RiderAvailability.BUSY
            if new_active_count >= int(locked_rider.max_order_capacity)
            else RiderAvailability.AVAILABLE
        )

        # Conditional updates act as defense-in-depth alongside FOR UPDATE locks.
        offer_res = db.execute(
            update(DispatchOffer)
            .where(
                DispatchOffer.id == offer.id,
                DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
                DispatchOffer.expires_at > now_dt,
            )
            .values(offer_status=DispatchOfferStatus.ACCEPTED, accepted_at=now_dt)
            .execution_options(synchronize_session="fetch")
        )
        if offer_res.rowcount != 1:
            db.rollback()
            return "conflict", "Offer could not be accepted because it changed or expired.", None

        order_res = db.execute(
            update(Order)
            .where(
                Order.id == order.id,
                Order.order_status == OrderStatus.READY_FOR_PICKUP,
                Order.assigned_rider_id.is_(None),
            )
            .values(
                order_status=OrderStatus.ASSIGNED,
                assigned_rider_id=locked_rider.id,
                updated_at=now_dt,
            )
            .execution_options(synchronize_session="fetch")
        )
        if order_res.rowcount != 1:
            db.rollback()
            return "conflict", "Order is no longer available for assignment.", None

        rider_res = db.execute(
            update(RiderProfile)
            .where(
                RiderProfile.id == locked_rider.id,
                RiderProfile.availability_status == RiderAvailability.AVAILABLE,
                RiderProfile.current_active_order_count < RiderProfile.max_order_capacity,
            )
            .values(
                availability_status=new_availability,
                current_active_order_count=new_active_count,
                updated_at=now_dt,
            )
            .execution_options(synchronize_session="fetch")
        )
        if rider_res.rowcount != 1:
            db.rollback()
            return "conflict", "Rider capacity changed; offer could not be accepted.", None

        db.add(
            OrderStatusHistory(
                order_id=order.id,
                previous_status=OrderStatus.READY_FOR_PICKUP,
                new_status=OrderStatus.ASSIGNED,
                changed_by_user_id=locked_rider.user_id,
                created_at=now_dt,
            )
        )
        tracking_payload = {
            "order_id": str(order.id),
            "previous_status": OrderStatus.READY_FOR_PICKUP.value,
            "order_status": OrderStatus.ASSIGNED.value,
            "external_status": to_external_status(OrderStatus.ASSIGNED).value,
            "assigned_rider_id": str(locked_rider.id),
            "updated_at": now_dt.isoformat(),
        }
        tracking_outbox_row = enqueue_outbox_event(
            db,
            event_type="order_status_updated",
            aggregate_type=TRACKING_OUTBOX_AGGREGATE_TYPE,
            aggregate_id=order.id,
            payload=tracking_payload,
            now=now_dt,
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return "conflict", "Order already has an accepted offer.", None

        return "accepted", OfferActionResponse(
            offer_id=offer.id,
            order_id=order.id,
            rider_id=locked_rider.id,
            offer_status=DispatchOfferStatus.ACCEPTED,
            order_status=OrderStatus.ASSIGNED,
            external_order_status=to_external_status(OrderStatus.ASSIGNED),
            accepted_at=now_dt,
            dispatch_reenqueued=False,
            message="Offer accepted and order assigned to you.",
        ), (tracking_outbox_row.event_id, tracking_payload)

    outcome, payload, tracking_event = run_with_tx_retry(db, _accept_tx, operation_name="accept_rider_offer")
    if outcome == "conflict":
        raise ConflictError(payload)

    logger.info(
        "Dispatch offer accepted",
        extra={
            "offer_id": str(payload.offer_id),
            "order_id": str(payload.order_id),
            "rider_id": str(payload.rider_id),
        },
    )

    # Part 9: Immediate low-latency publish for ALREADY-COMMITTED tracking outbox row.
    # If Redis is down or the process crashes here, dispatch_worker.py retries it safely.
    if redis is not None and settings is not None and tracking_event is not None:
        ev_id, ev_payload = tracking_event
        publish_committed_tracking_event(
            db,
            redis,
            order_id=payload.order_id,
            event_id=ev_id,
            event_type="order_status_updated",
            payload=ev_payload,
            settings=settings,
            now=now_dt,
        )
        try:
            order_with_rest = db.scalar(
                select(Order)
                .where(Order.id == payload.order_id)
                .options(selectinload(Order.restaurant))
            )
            rider_loc = get_rider_latest_location(
                redis, payload.rider_id, settings=settings, now=now_dt
            )
            if order_with_rest is not None:
                eta = calculate_order_eta(
                    order_with_rest, rider_loc, settings=settings, now=now_dt
                )
                if eta is not None:
                    publish_tracking_event(
                        redis,
                        order_id=payload.order_id,
                        event_type="eta_updated",
                        payload={"order_id": str(payload.order_id), "eta": eta},
                        settings=settings,
                        now=now_dt,
                    )
        except Exception:
            pass

    return payload


def reject_rider_offer(
    db: Session,
    redis: Redis | None = None,
    *,
    rider_profile: RiderProfile,
    offer_id: uuid.UUID,
    settings: Settings,
    now: datetime | None = None,
) -> OfferActionResponse:
    """Concurrency-safe offer rejection using canonical Order -> DispatchOffer locking."""
    del redis, settings  # Outbox publisher handles Redis Streams publication reliably.
    now_dt = _resolve_now(now)
    rider_profile_id = rider_profile.id

    preview = db.execute(
        select(DispatchOffer.order_id, DispatchOffer.rider_id).where(DispatchOffer.id == offer_id)
    ).first()
    if preview is None or preview.rider_id != rider_profile_id:
        raise NotFoundError("Dispatch offer not found.")
    order_id: uuid.UUID = preview.order_id

    def _reject_tx() -> tuple[str, Any]:
        order = _lock_order(db, order_id)
        offer = _lock_offer(db, offer_id)
        if offer is None or offer.rider_id != rider_profile_id:
            db.rollback()
            raise NotFoundError("Dispatch offer not found.")

        if offer.offer_status != DispatchOfferStatus.PENDING:
            db.commit()
            return "conflict", f"Offer cannot be rejected in status '{offer.offer_status.value}'."

        if _as_utc(offer.expires_at) <= now_dt:
            offer.offer_status = DispatchOfferStatus.EXPIRED
            if order is not None and _is_order_dispatch_eligible(db, order)[0]:
                enqueue_outbox_event(
                    db,
                    event_type="offer_expired",
                    aggregate_id=order.id,
                    payload={"trigger_offer_id": str(offer.id)},
                    now=now_dt,
                )
            db.commit()
            return "conflict", "Offer has already expired."

        offer.offer_status = DispatchOfferStatus.REJECTED
        reenqueued = False
        order_status = order.order_status if order is not None else OrderStatus.READY_FOR_PICKUP
        if order is not None and _is_order_dispatch_eligible(db, order)[0]:
            enqueue_outbox_event(
                db,
                event_type="offer_rejected",
                aggregate_id=order.id,
                payload={"trigger_offer_id": str(offer.id)},
                now=now_dt,
            )
            reenqueued = True
        db.commit()

        return "rejected", OfferActionResponse(
            offer_id=offer.id,
            order_id=order_id,
            rider_id=rider_profile_id,
            offer_status=DispatchOfferStatus.REJECTED,
            order_status=order_status,
            external_order_status=to_external_status(order_status),
            accepted_at=None,
            dispatch_reenqueued=reenqueued,
            message=(
                "Offer rejected. Order re-queued for the next eligible rider."
                if reenqueued
                else "Offer rejected."
            ),
        )

    outcome, payload = run_with_tx_retry(db, _reject_tx, operation_name="reject_rider_offer")
    if outcome == "conflict":
        raise ConflictError(payload)

    logger.info(
        "Dispatch offer rejected",
        extra={
            "offer_id": str(payload.offer_id),
            "order_id": str(payload.order_id),
            "rider_id": str(payload.rider_id),
            "dispatch_reenqueued": payload.dispatch_reenqueued,
        },
    )
    return payload
