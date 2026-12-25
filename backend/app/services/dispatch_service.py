"""Part 7 rider selection, offer lifecycle, 30-second expiry, and dispatch processing."""

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import case, select, update
from sqlalchemy.orm import Session, selectinload

from app.config.settings import Settings
from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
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
from app.services.dispatch_outbox_service import enqueue_outbox_event
from app.services.order_state_machine import to_external_status
from app.services.rider_location_service import find_nearby_riders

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
    except (RedisError, AttributeError):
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


def process_dispatch_job(
    db: Session,
    redis: Redis,
    *,
    job: dict[str, str],
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Consume a single dispatch job idempotently and create at most one pending 30s offer."""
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

    order = db.scalar(
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.restaurant), selectinload(Order.payments))
    )
    if order is None:
        logger.warning(
            "Dispatch job references missing order",
            extra={"order_id": str(order_id), "event_id": event_id},
        )
        _mark_event_processed(redis, event_id, settings)
        return {"outcome": "order_not_found", "order_id": str(order_id)}

    eligible, reason = _is_order_dispatch_eligible(db, order)
    if not eligible:
        logger.info(
            "Skipping dispatch for ineligible order",
            extra={
                "order_id": str(order_id),
                "reason": reason,
                "event_id": event_id,
            },
        )
        _mark_event_processed(redis, event_id, settings)
        return {"outcome": "ineligible_order", "order_id": str(order_id), "reason": reason}

    # Expire any overdue pending offer on this order before deciding next candidate.
    existing_pending = db.scalars(
        select(DispatchOffer).where(
            DispatchOffer.order_id == order.id,
            DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
        )
    ).all()
    expired_any = False
    for pending in existing_pending:
        if _as_utc(pending.expires_at) <= now_dt:
            db.execute(
                update(DispatchOffer)
                .where(
                    DispatchOffer.id == pending.id,
                    DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
                )
                .values(offer_status=DispatchOfferStatus.EXPIRED)
            )
            expired_any = True
        else:
            _mark_event_processed(redis, event_id, settings)
            return {
                "outcome": "offer_already_pending",
                "order_id": str(order.id),
                "offer_id": str(pending.id),
                "rider_id": str(pending.rider_id),
            }
    if expired_any:
        db.commit()

    selected = select_next_eligible_rider(
        db, redis, order=order, settings=settings, now=now_dt
    )
    if selected is None:
        # Order explicitly remains READY_FOR_PICKUP (dispatch-pending); never falsely assigned.
        logger.warning(
            "No eligible rider found for order; order remains ready_for_pickup pending dispatch",
            extra={
                "order_id": str(order.id),
                "event_id": event_id,
                "radius_km": settings.dispatch_search_radius_km,
            },
        )
        _mark_event_processed(redis, event_id, settings)
        return {"outcome": "no_eligible_rider", "order_id": str(order.id)}

    rider_profile, distance_km = selected
    expires_at = now_dt + timedelta(seconds=settings.dispatch_offer_expiry_seconds)
    offer = DispatchOffer(
        order_id=order.id,
        rider_id=rider_profile.id,
        offer_status=DispatchOfferStatus.PENDING,
        created_at=now_dt,
        expires_at=expires_at,
        accepted_at=None,
    )
    db.add(offer)
    db.commit()
    db.refresh(offer)
    _mark_event_processed(redis, event_id, settings)

    logger.info(
        "Created dispatch offer for rider",
        extra={
            "offer_id": str(offer.id),
            "order_id": str(order.id),
            "rider_id": str(rider_profile.id),
            "distance_km": distance_km,
            "expires_at": expires_at.isoformat(),
            "event_id": event_id,
        },
    )
    return {
        "outcome": "offer_created",
        "order_id": str(order.id),
        "offer_id": str(offer.id),
        "rider_id": str(rider_profile.id),
        "distance_km": distance_km,
        "expires_at": expires_at.isoformat(),
    }


def expire_overdue_offers(
    db: Session,
    redis: Redis | None = None,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Expire pending offers past `expires_at` and record `offer_expired` outbox events atomically."""
    del redis  # Redis publication is now performed reliably by the outbox publisher.
    now_dt = _resolve_now(now)
    overdue = db.scalars(
        select(DispatchOffer)
        .where(
            DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
            DispatchOffer.expires_at <= now_dt,
        )
        .order_by(DispatchOffer.expires_at.asc())
    ).all()

    expired_offer_ids: list[str] = []
    reenqueued_order_ids: list[str] = []
    outbox_event_ids: list[str] = []

    for offer in overdue:
        result = db.execute(
            update(DispatchOffer)
            .where(
                DispatchOffer.id == offer.id,
                DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
            )
            .values(offer_status=DispatchOfferStatus.EXPIRED)
            .execution_options(synchronize_session="fetch")
        )
        if result.rowcount != 1:
            db.rollback()
            continue

        expired_offer_ids.append(str(offer.id))
        order = db.get(Order, offer.order_id)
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
                reenqueued_order_ids.append(str(order.id))
                outbox_event_ids.append(outbox_row.event_id)
            else:
                logger.info(
                    "Expired offer for order that is no longer eligible; stopping dispatch",
                    extra={"offer_id": str(offer.id), "order_id": str(order.id), "reason": reason},
                )
        db.commit()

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
) -> OfferActionResponse:
    """Accept a pending dispatch offer for the owning rider using conditional checks.

    Part 8 boundary: this uses single-transaction conditional UPDATEs to prevent
    obviously invalid state transitions; deeper multi-worker row-locking and
    race-condition stress hardening are reserved for Part 8.
    """
    now_dt = _resolve_now(now)
    offer = db.scalar(
        select(DispatchOffer)
        .where(DispatchOffer.id == offer_id)
        .options(selectinload(DispatchOffer.order))
    )
    if offer is None or offer.rider_id != rider_profile.id:
        raise NotFoundError("Dispatch offer not found.")

    if offer.offer_status != DispatchOfferStatus.PENDING:
        raise ConflictError(
            f"Offer cannot be accepted in status '{offer.offer_status.value}'."
        )

    expires_at = _as_utc(offer.expires_at)
    if expires_at <= now_dt:
        db.execute(
            update(DispatchOffer)
            .where(
                DispatchOffer.id == offer.id,
                DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
            )
            .values(offer_status=DispatchOfferStatus.EXPIRED)
        )
        db.commit()
        raise ConflictError("Offer has expired and cannot be accepted.")

    order = offer.order
    if order is None:
        raise ConflictError("Associated order is no longer available.")

    eligible, reason = _is_order_dispatch_eligible(db, order)
    if not eligible:
        db.execute(
            update(DispatchOffer)
            .where(
                DispatchOffer.id == offer.id,
                DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
            )
            .values(offer_status=DispatchOfferStatus.CANCELLED)
        )
        db.commit()
        raise ConflictError(f"Order is no longer eligible for dispatch ({reason}).")

    if rider_profile.availability_status != RiderAvailability.AVAILABLE:
        raise ConflictError("You must be AVAILABLE to accept a delivery offer.")
    if rider_profile.current_active_order_count >= rider_profile.max_order_capacity:
        raise ConflictError("You are already at maximum active order capacity.")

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
        raise ConflictError("Offer could not be accepted because it changed or expired.")

    order_res = db.execute(
        update(Order)
        .where(
            Order.id == order.id,
            Order.order_status == OrderStatus.READY_FOR_PICKUP,
            Order.assigned_rider_id.is_(None),
        )
        .values(
            order_status=OrderStatus.ASSIGNED,
            assigned_rider_id=rider_profile.id,
            updated_at=now_dt,
        )
    )
    if order_res.rowcount != 1:
        db.rollback()
        raise ConflictError("Order is no longer available for assignment.")

    rider_res = db.execute(
        update(RiderProfile)
        .where(
            RiderProfile.id == rider_profile.id,
            RiderProfile.availability_status == RiderAvailability.AVAILABLE,
            RiderProfile.current_active_order_count < RiderProfile.max_order_capacity,
        )
        .values(
            availability_status=RiderAvailability.BUSY,
            current_active_order_count=RiderProfile.current_active_order_count + 1,
            updated_at=now_dt,
        )
    )
    if rider_res.rowcount != 1:
        db.rollback()
        raise ConflictError("Rider availability changed; offer could not be accepted.")

    db.add(
        OrderStatusHistory(
            order_id=order.id,
            previous_status=OrderStatus.READY_FOR_PICKUP,
            new_status=OrderStatus.ASSIGNED,
            changed_by_user_id=rider_profile.user_id,
            created_at=now_dt,
        )
    )
    db.commit()

    logger.info(
        "Dispatch offer accepted",
        extra={
            "offer_id": str(offer.id),
            "order_id": str(order.id),
            "rider_id": str(rider_profile.id),
        },
    )
    return OfferActionResponse(
        offer_id=offer.id,
        order_id=order.id,
        rider_id=rider_profile.id,
        offer_status=DispatchOfferStatus.ACCEPTED,
        order_status=OrderStatus.ASSIGNED,
        external_order_status=to_external_status(OrderStatus.ASSIGNED),
        accepted_at=now_dt,
        dispatch_reenqueued=False,
        message="Offer accepted and order assigned to you.",
    )


def reject_rider_offer(
    db: Session,
    redis: Redis | None = None,
    *,
    rider_profile: RiderProfile,
    offer_id: uuid.UUID,
    settings: Settings,
    now: datetime | None = None,
) -> OfferActionResponse:
    """Reject a pending offer and record `offer_rejected` outbox event atomically."""
    del redis, settings  # Outbox publisher handles Redis Streams publication reliably.
    now_dt = _resolve_now(now)
    offer = db.scalar(
        select(DispatchOffer)
        .where(DispatchOffer.id == offer_id)
        .options(selectinload(DispatchOffer.order))
    )
    if offer is None or offer.rider_id != rider_profile.id:
        raise NotFoundError("Dispatch offer not found.")

    if offer.offer_status != DispatchOfferStatus.PENDING:
        raise ConflictError(
            f"Offer cannot be rejected in status '{offer.offer_status.value}'."
        )

    order = offer.order
    expires_at = _as_utc(offer.expires_at)
    if expires_at <= now_dt:
        res = db.execute(
            update(DispatchOffer)
            .where(
                DispatchOffer.id == offer.id,
                DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
            )
            .values(offer_status=DispatchOfferStatus.EXPIRED)
            .execution_options(synchronize_session="fetch")
        )
        # Only enqueue offer_expired if THIS transaction transitioned the offer from PENDING.
        if res.rowcount == 1 and order is not None and _is_order_dispatch_eligible(db, order)[0]:
            enqueue_outbox_event(
                db,
                event_type="offer_expired",
                aggregate_id=order.id,
                payload={"trigger_offer_id": str(offer.id)},
                now=now_dt,
            )
        db.commit()
        raise ConflictError("Offer has already expired.")

    res = db.execute(
        update(DispatchOffer)
        .where(
            DispatchOffer.id == offer.id,
            DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
        )
        .values(offer_status=DispatchOfferStatus.REJECTED)
        .execution_options(synchronize_session="fetch")
    )
    if res.rowcount != 1:
        db.rollback()
        raise ConflictError("Offer status changed concurrently; please refresh.")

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

    logger.info(
        "Dispatch offer rejected",
        extra={
            "offer_id": str(offer.id),
            "order_id": str(offer.order_id),
            "rider_id": str(rider_profile.id),
            "dispatch_reenqueued": reenqueued,
        },
    )
    return OfferActionResponse(
        offer_id=offer.id,
        order_id=offer.order_id,
        rider_id=rider_profile.id,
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
