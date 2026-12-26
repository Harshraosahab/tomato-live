"""Part 11 smart order batching: eligibility, greedy route ordering, concurrency-safe creation & lifecycle.

Concurrency invariants:
- Reuses Part 8 canonical PostgreSQL lock order: Order (sorted by id) -> DispatchOffer (sorted by id) -> RiderProfile.
- Zero Redis/network I/O executes while database row locks are held.
- Partial unique index `uq_dispatch_batch_orders_one_active_per_order` guarantees an order
  never belongs to multiple active batches even across competing workers.
- All distances are straight-line Haversine estimates (clearly marked approximate, not road navigation).
"""

import math
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from redis import Redis
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.config.settings import Settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.core.logging import get_logger
from app.database.tx import is_postgresql, run_with_tx_retry
from app.models.batch import DispatchBatch, DispatchBatchOrder
from app.models.dispatch import DispatchOffer
from app.models.enums import (
    AccountStatus,
    BatchStatus,
    DispatchOfferStatus,
    OrderStatus,
    PaymentStatus,
    RiderAvailability,
    UserRole,
)
from app.models.mixins import utc_now
from app.models.order import Order, OrderStatusHistory
from app.models.rider import RiderProfile
from app.models.user import User
from app.schemas.batch import (
    BatchOrderSummary,
    BatchStopItem,
    CustomerBatchSummaryResponse,
    DispatchBatchResponse,
)
from app.services.dispatch_outbox_service import (
    TRACKING_OUTBOX_AGGREGATE_TYPE,
    enqueue_outbox_event,
    publish_committed_tracking_event,
)
from app.services.eta_service import haversine_distance_km
from app.services.order_state_machine import to_external_status
from app.services.payment_service import compute_effective_payment_status
from app.services.rider_location_service import find_nearby_riders

logger = get_logger(__name__)

TERMINAL_BATCH_STATUSES = frozenset({BatchStatus.COMPLETED, BatchStatus.CANCELLED})


def _resolve_now(now: datetime | None) -> datetime:
    if now is None:
        return utc_now()
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _has_successful_payment(order: Order) -> bool:
    return compute_effective_payment_status(order.payments or []) == PaymentStatus.SUCCESSFUL


def check_order_batch_eligibility(
    order: Order | None,
    *,
    active_batched_order_ids: set[uuid.UUID] | None = None,
) -> tuple[bool, str]:
    """Validate whether an order is eligible to enter a smart delivery batch."""
    if order is None:
        return False, "order_not_found"
    if order.order_status == OrderStatus.CANCELLED:
        return False, "order_cancelled"
    if order.order_status == OrderStatus.DELIVERED:
        return False, "order_delivered"
    if order.order_status != OrderStatus.READY_FOR_PICKUP:
        return False, "order_not_ready"
    if order.assigned_rider_id is not None:
        return False, "order_already_assigned"
    if active_batched_order_ids and order.id in active_batched_order_ids:
        return False, "order_already_in_active_batch"
    if not _has_successful_payment(order):
        return False, "payment_not_successful"
    if order.restaurant is None:
        return False, "missing_restaurant_coordinates"
    return True, "eligible"


def are_orders_geo_compatible(order_a: Order, order_b: Order, settings: Settings) -> tuple[bool, str]:
    """Check pairwise pickup & delivery proximity against configured batch limits."""
    pickup_dist = haversine_distance_km(
        float(order_a.restaurant.latitude),
        float(order_a.restaurant.longitude),
        float(order_b.restaurant.latitude),
        float(order_b.restaurant.longitude),
    )
    if pickup_dist > settings.batch_max_pickup_distance_km:
        return False, f"pickup_distance_exceeded:{pickup_dist:.2f}km"

    delivery_dist = haversine_distance_km(
        float(order_a.delivery_latitude),
        float(order_a.delivery_longitude),
        float(order_b.delivery_latitude),
        float(order_b.delivery_longitude),
    )
    if delivery_dist > settings.batch_max_delivery_distance_km:
        return False, f"delivery_distance_exceeded:{delivery_dist:.2f}km"

    return True, "compatible"


def build_greedy_batch_route(
    *,
    rider_lat: float,
    rider_lng: float,
    orders: list[Order],
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Order pickup and delivery stops using a bounded greedy nearest-feasible-stop heuristic.

    Guarantees:
    - Every order's pickup occurs strictly BEFORE its corresponding delivery.
    - Returns `None` if total approximate straight-line route distance exceeds
      `settings.batch_max_route_distance_km`.
    """
    if len(orders) < 2:
        return None

    now_dt = _resolve_now(now)
    picked_up: set[uuid.UUID] = set()
    delivered: set[uuid.UUID] = set()
    ordered_stops: list[dict[str, Any]] = []
    pickup_seq: dict[uuid.UUID, int] = {}
    delivery_seq: dict[uuid.UUID, int] = {}

    cur_lat = float(rider_lat)
    cur_lng = float(rider_lng)
    total_km = 0.0
    seq = 1

    while len(delivered) < len(orders):
        candidates: list[tuple[float, str, Order, float, float]] = []
        for o in orders:
            if o.id not in picked_up:
                rlat, rlng = float(o.restaurant.latitude), float(o.restaurant.longitude)
                d = haversine_distance_km(cur_lat, cur_lng, rlat, rlng)
                candidates.append((d, "pickup", o, rlat, rlng))
            elif o.id not in delivered:
                dlat, dlng = float(o.delivery_latitude), float(o.delivery_longitude)
                d = haversine_distance_km(cur_lat, cur_lng, dlat, dlng)
                candidates.append((d, "delivery", o, dlat, dlng))

        # Prefer nearest feasible stop; break ties by pickup before delivery.
        candidates.sort(key=lambda item: (item[0], 0 if item[1] == "pickup" else 1))
        leg_km, stop_type, chosen, next_lat, next_lng = candidates[0]
        total_km += leg_km
        cur_lat, cur_lng = next_lat, next_lng

        ordered_stops.append(
            {
                "sequence": seq,
                "stop_type": stop_type,
                "order_id": chosen.id,
                "lat": next_lat,
                "lng": next_lng,
            }
        )
        if stop_type == "pickup":
            picked_up.add(chosen.id)
            pickup_seq[chosen.id] = seq
        else:
            delivered.add(chosen.id)
            delivery_seq[chosen.id] = seq
        seq += 1

    if total_km > settings.batch_max_route_distance_km:
        return None

    speed_kmh = float(settings.eta_average_speed_kmh)
    est_minutes = max(1, math.ceil((total_km / speed_kmh) * 60.0)) if total_km > 0 else 1
    return {
        "stops": ordered_stops,
        "pickup_seq": pickup_seq,
        "delivery_seq": delivery_seq,
        "total_route_distance_km": round(total_km, 3),
        "estimated_completion_minutes": est_minutes,
        "estimated_completion_at": now_dt + timedelta(minutes=est_minutes),
    }


def _find_compatible_orders(
    db: Session,
    *,
    trigger_order: Order,
    max_orders: int,
    settings: Settings,
) -> list[Order]:
    """Bounded query for compatible READY_FOR_PICKUP unassigned orders (zero N+1)."""
    active_ids = set(
        db.scalars(
            select(DispatchBatchOrder.order_id).where(DispatchBatchOrder.is_active.is_(True))
        ).all()
    )
    ok, _ = check_order_batch_eligibility(trigger_order, active_batched_order_ids=active_ids)
    if not ok:
        return []

    others = db.scalars(
        select(Order)
        .where(
            Order.id != trigger_order.id,
            Order.order_status == OrderStatus.READY_FOR_PICKUP,
            Order.assigned_rider_id.is_(None),
        )
        .options(selectinload(Order.restaurant), selectinload(Order.payments))
        .order_by(Order.created_at.asc())
        .limit(20)
    ).all()

    selected: list[Order] = [trigger_order]
    for cand in others:
        if len(selected) >= max_orders:
            break
        elig, _ = check_order_batch_eligibility(cand, active_batched_order_ids=active_ids)
        if not elig:
            continue
        compat = True
        for chosen in selected:
            is_ok, _ = are_orders_geo_compatible(chosen, cand, settings)
            if not is_ok:
                compat = False
                break
        if compat:
            selected.append(cand)
    return selected


def try_create_and_assign_batch(
    db: Session,
    redis: Redis | None,
    *,
    trigger_order_id: uuid.UUID,
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Attempt to form and atomically assign a beneficial multi-order batch.

    Returns a summary dict when a batch is created, or `None` when single-order dispatch
    should proceed instead.
    """
    if not settings.batching_enabled or redis is None:
        return None

    now_dt = _resolve_now(now)
    max_orders = max(2, int(settings.batch_max_orders))

    # Phase 1: Unlocked candidate lookup + Redis GEO (zero DB locks held during Redis I/O).
    trigger = db.scalar(
        select(Order)
        .where(Order.id == trigger_order_id)
        .options(selectinload(Order.restaurant), selectinload(Order.payments))
    )
    if trigger is None:
        return None

    group = _find_compatible_orders(
        db,
        trigger_order=trigger,
        max_orders=max_orders,
        settings=settings,
    )
    if len(group) < 2:
        return None

    nearby = find_nearby_riders(
        redis,
        lat=float(trigger.restaurant.latitude),
        lng=float(trigger.restaurant.longitude),
        radius_km=settings.dispatch_search_radius_km,
        count=settings.dispatch_max_candidates,
        settings=settings,
        now=now_dt,
    )
    if not nearby:
        return None

    # Release read transaction before locking phase.
    db.commit()

    # Evaluate riders with enough capacity and feasible greedy route within distance limits.
    chosen_rider_id: uuid.UUID | None = None
    chosen_route: dict[str, Any] | None = None
    group_ids = sorted([o.id for o in group], key=str)

    for cand in nearby:
        profile = db.get(RiderProfile, uuid.UUID(str(cand.rider_id)))
        if profile is None:
            continue
        remaining_cap = int(profile.max_order_capacity) - int(profile.current_active_order_count)
        if remaining_cap < len(group):
            continue
        if profile.availability_status != RiderAvailability.AVAILABLE:
            continue
        route = build_greedy_batch_route(
            rider_lat=float(cand.lat),
            rider_lng=float(cand.lng),
            orders=group,
            settings=settings,
            now=now_dt,
        )
        if route is not None:
            # Part 14: Reject batches whose projected approximate route duration would breach SLA.
            if settings.sla_priority_enabled:
                from app.services.sla_service import check_batch_sla_compatibility

                sla_ok, sla_reason = check_batch_sla_compatibility(
                    group,
                    estimated_route_minutes=route["estimated_completion_minutes"],
                    settings=settings,
                    now=now_dt,
                )
                if not sla_ok:
                    logger.info(
                        "Skipping candidate batch due to projected SLA violation",
                        extra={"reason": sla_reason, "estimated_minutes": route["estimated_completion_minutes"]},
                    )
                    continue
            chosen_rider_id = profile.id
            chosen_route = route
            break

    db.commit()
    if chosen_rider_id is None or chosen_route is None:
        return None

    # Phase 2: Short atomic transaction using canonical lock order:
    # Order (sorted id ASC) -> DispatchOffer (sorted id ASC) -> RiderProfile.
    def _create_batch_tx() -> tuple[str, dict[str, Any], list[tuple[str, dict[str, Any]]]]:
        order_stmt = (
            select(Order)
            .where(Order.id.in_(group_ids))
            .options(selectinload(Order.restaurant), selectinload(Order.payments))
            .order_by(Order.id.asc())
        )
        if is_postgresql(db):
            order_stmt = order_stmt.with_for_update()
        locked_orders = list(
            db.scalars(order_stmt.execution_options(populate_existing=True)).all()
        )
        if len(locked_orders) != len(group_ids):
            db.rollback()
            return "conflict", {"reason": "orders_missing"}, []

        active_batched = set(
            db.scalars(
                select(DispatchBatchOrder.order_id).where(
                    DispatchBatchOrder.order_id.in_(group_ids),
                    DispatchBatchOrder.is_active.is_(True),
                )
            ).all()
        )
        for o in locked_orders:
            ok, reason = check_order_batch_eligibility(o, active_batched_order_ids=active_batched)
            if not ok:
                db.rollback()
                return "conflict", {"reason": reason, "order_id": str(o.id)}, []

        offer_stmt = (
            select(DispatchOffer)
            .where(
                DispatchOffer.order_id.in_(group_ids),
                DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
            )
            .order_by(DispatchOffer.id.asc())
        )
        if is_postgresql(db):
            offer_stmt = offer_stmt.with_for_update()
        pending_offers = list(
            db.scalars(offer_stmt.execution_options(populate_existing=True)).all()
        )

        rider_stmt = (
            select(RiderProfile)
            .where(RiderProfile.id == chosen_rider_id)
            .options(selectinload(RiderProfile.user))
        )
        if is_postgresql(db):
            rider_stmt = rider_stmt.with_for_update()
        locked_rider = db.scalar(rider_stmt.execution_options(populate_existing=True))

        if (
            locked_rider is None
            or locked_rider.user is None
            or locked_rider.user.account_status != AccountStatus.ACTIVE
            or locked_rider.availability_status != RiderAvailability.AVAILABLE
        ):
            db.rollback()
            return "conflict", {"reason": "rider_unavailable"}, []

        remaining_cap = int(locked_rider.max_order_capacity) - int(
            locked_rider.current_active_order_count
        )
        if remaining_cap < len(locked_orders):
            db.rollback()
            return "conflict", {"reason": "rider_insufficient_capacity"}, []

        batch = DispatchBatch(
            rider_id=locked_rider.id,
            batch_status=BatchStatus.ASSIGNED,
            max_capacity=max(2, len(locked_orders)),
            current_order_count=len(locked_orders),
            total_route_distance_km=Decimal(str(chosen_route["total_route_distance_km"])),
            estimated_completion_minutes=chosen_route["estimated_completion_minutes"],
            estimated_completion_at=chosen_route["estimated_completion_at"],
            created_at=now_dt,
            updated_at=now_dt,
        )
        db.add(batch)
        db.flush()

        # Cancel any lingering pending individual offers cleanly.
        for po in pending_offers:
            po.offer_status = DispatchOfferStatus.CANCELLED

        # Sort orders by pickup sequence for deterministic `stop_sequence`.
        ordered_by_pickup = sorted(
            locked_orders,
            key=lambda ord_obj: chosen_route["pickup_seq"][ord_obj.id],
        )
        tracking_events: list[tuple[str, dict[str, Any]]] = []

        for idx, ord_obj in enumerate(ordered_by_pickup, start=1):
            db.add(
                DispatchBatchOrder(
                    batch_id=batch.id,
                    order_id=ord_obj.id,
                    stop_sequence=idx,
                    pickup_sequence=chosen_route["pickup_seq"][ord_obj.id],
                    delivery_sequence=chosen_route["delivery_seq"][ord_obj.id],
                    is_active=True,
                    assigned_at=now_dt,
                )
            )
            order_res = db.execute(
                update(Order)
                .where(
                    Order.id == ord_obj.id,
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
                return "conflict", {"reason": "order_race"}, []

            db.add(
                OrderStatusHistory(
                    order_id=ord_obj.id,
                    previous_status=OrderStatus.READY_FOR_PICKUP,
                    new_status=OrderStatus.ASSIGNED,
                    changed_by_user_id=locked_rider.user_id,
                    created_at=now_dt,
                )
            )
            t_payload = {
                "order_id": str(ord_obj.id),
                "previous_status": OrderStatus.READY_FOR_PICKUP.value,
                "order_status": OrderStatus.ASSIGNED.value,
                "external_status": to_external_status(OrderStatus.ASSIGNED).value,
                "assigned_rider_id": str(locked_rider.id),
                "batch_id": str(batch.id),
                "updated_at": now_dt.isoformat(),
            }
            ev = enqueue_outbox_event(
                db,
                event_type="order_status_updated",
                aggregate_type=TRACKING_OUTBOX_AGGREGATE_TYPE,
                aggregate_id=ord_obj.id,
                payload=t_payload,
                now=now_dt,
            )
            tracking_events.append((ev.event_id, t_payload))

        new_count = int(locked_rider.current_active_order_count) + len(locked_orders)
        new_avail = (
            RiderAvailability.BUSY
            if new_count >= int(locked_rider.max_order_capacity)
            else RiderAvailability.AVAILABLE
        )
        rider_res = db.execute(
            update(RiderProfile)
            .where(
                RiderProfile.id == locked_rider.id,
                RiderProfile.current_active_order_count == locked_rider.current_active_order_count,
            )
            .values(
                current_active_order_count=new_count,
                availability_status=new_avail,
                updated_at=now_dt,
            )
            .execution_options(synchronize_session="fetch")
        )
        if rider_res.rowcount != 1:
            db.rollback()
            return "conflict", {"reason": "rider_capacity_race"}, []

        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return "conflict", {"reason": "unique_constraint_conflict"}, []

        return (
            "created",
            {
                "outcome": "batch_created",
                "batch_id": str(batch.id),
                "rider_id": str(locked_rider.id),
                "order_ids": [str(o.id) for o in ordered_by_pickup],
                "total_route_distance_km": chosen_route["total_route_distance_km"],
                "estimated_completion_minutes": chosen_route["estimated_completion_minutes"],
            },
            tracking_events,
        )

    status_tag, res_payload, tracking_events = run_with_tx_retry(
        db, _create_batch_tx, operation_name="create_dispatch_batch"
    )
    if status_tag != "created":
        logger.info(
            "Skipped batch creation due to concurrent eligibility/capacity conflict",
            extra=res_payload,
        )
        return None

    # Phase 3: Immediate low-latency tracking publish outside DB locks.
    for ev_id, t_payload in tracking_events:
        publish_committed_tracking_event(
            db,
            redis,
            order_id=uuid.UUID(t_payload["order_id"]),
            event_id=ev_id,
            event_type="order_status_updated",
            payload=t_payload,
            settings=settings,
            now=now_dt,
        )

    logger.info("Created smart delivery batch", extra=res_payload)
    return res_payload


def _recompute_batch_state(batch: DispatchBatch, members: list[DispatchBatchOrder], now_dt: datetime) -> None:
    """Derive authoritative batch status & active count from its member orders."""
    active_members = [m for m in members if m.is_active]
    batch.current_order_count = len(active_members)
    batch.updated_at = now_dt

    if not active_members:
        any_delivered = any(m.delivered_at is not None for m in members)
        batch.batch_status = BatchStatus.COMPLETED if any_delivered else BatchStatus.CANCELLED
        batch.completed_at = batch.completed_at or now_dt
        return

    if any(m.picked_up_at is not None for m in active_members):
        all_picked = all(m.picked_up_at is not None for m in active_members)
        batch.batch_status = (
            BatchStatus.IN_TRANSIT if all_picked else BatchStatus.PICKUP_IN_PROGRESS
        )


def sync_batch_on_order_status_change(
    db: Session,
    *,
    order_id: uuid.UUID,
    new_status: OrderStatus,
    now: datetime,
) -> None:
    """Keep DispatchBatch/DispatchBatchOrder synchronized inside an order status transaction."""
    member = db.scalar(
        select(DispatchBatchOrder).where(
            DispatchBatchOrder.order_id == order_id,
            DispatchBatchOrder.is_active.is_(True),
        )
    )
    if member is None:
        return

    batch = db.get(DispatchBatch, member.batch_id)
    if batch is None:
        return

    if new_status == OrderStatus.PICKED_UP:
        member.picked_up_at = member.picked_up_at or now
    elif new_status == OrderStatus.DELIVERED:
        member.picked_up_at = member.picked_up_at or now
        member.delivered_at = member.delivered_at or now
        member.completed_at = member.completed_at or now
        member.is_active = False
    elif new_status == OrderStatus.CANCELLED:
        member.cancelled_at = member.cancelled_at or now
        member.completed_at = member.completed_at or now
        member.is_active = False

    db.flush()
    all_members = list(
        db.scalars(
            select(DispatchBatchOrder).where(DispatchBatchOrder.batch_id == batch.id)
        ).all()
    )
    _recompute_batch_state(batch, all_members, now)


def _load_batch_with_relations(db: Session, batch_id: uuid.UUID) -> DispatchBatch | None:
    return db.scalar(
        select(DispatchBatch)
        .where(DispatchBatch.id == batch_id)
        .options(
            selectinload(DispatchBatch.batch_orders)
            .selectinload(DispatchBatchOrder.order)
            .selectinload(Order.restaurant)
        )
    )


def serialize_batch_for_actor(
    db: Session,
    *,
    batch: DispatchBatch,
    actor: User,
) -> DispatchBatchResponse | CustomerBatchSummaryResponse:
    """Return strictly authorization-scoped batch representation (no cross-customer PII)."""
    members = list(batch.batch_orders or [])

    if actor.role == UserRole.CUSTOMER:
        own = next(
            (m for m in members if m.order and m.order.customer_user_id == actor.id),
            None,
        )
        if own is None:
            raise NotFoundError("Batch not found.")
        return _build_customer_summary(batch, members, own)

    if actor.role == UserRole.RIDER:
        profile = db.scalar(select(RiderProfile).where(RiderProfile.user_id == actor.id))
        if profile is None or batch.rider_id != profile.id:
            raise ForbiddenError("You can only access your own delivery batches.")
        visible_members = members
    elif actor.role == UserRole.RESTAURANT:
        visible_members = [
            m
            for m in members
            if m.order and m.order.restaurant and m.order.restaurant.owner_user_id == actor.id
        ]
        if not visible_members:
            raise NotFoundError("Batch not found.")
    elif actor.role == UserRole.ADMIN:
        visible_members = members
    else:
        raise ForbiddenError("Not authorized to view this batch.")

    order_items: list[BatchOrderSummary] = []
    stops: list[BatchStopItem] = []

    for m in visible_members:
        o = m.order
        rest = o.restaurant if o else None
        order_items.append(
            BatchOrderSummary(
                order_id=m.order_id,
                restaurant_id=rest.id if rest else None,
                restaurant_name=rest.name if rest else None,
                pickup_address=rest.address if rest else None,
                delivery_address=o.delivery_address if o else None,
                order_status=o.order_status if o else OrderStatus.PENDING,
                external_status=to_external_status(o.order_status if o else OrderStatus.PENDING),
                stop_sequence=m.stop_sequence,
                pickup_sequence=m.pickup_sequence,
                delivery_sequence=m.delivery_sequence,
                is_active=bool(m.is_active),
                assigned_at=m.assigned_at,
                picked_up_at=m.picked_up_at,
                delivered_at=m.delivered_at,
                cancelled_at=m.cancelled_at,
                completed_at=m.completed_at,
            )
        )
        if o is not None:
            stops.append(
                BatchStopItem(
                    sequence=m.pickup_sequence,
                    stop_type="pickup",
                    order_id=o.id,
                    label=f"Pickup: {rest.name if rest else 'Restaurant'}",
                    address=rest.address if rest else None,
                    latitude=rest.latitude if rest else None,
                    longitude=rest.longitude if rest else None,
                    completed=m.picked_up_at is not None or m.cancelled_at is not None,
                )
            )
            stops.append(
                BatchStopItem(
                    sequence=m.delivery_sequence,
                    stop_type="delivery",
                    order_id=o.id,
                    label=f"Deliver Order {str(o.id)[:8]}",
                    address=o.delivery_address,
                    latitude=o.delivery_latitude,
                    longitude=o.delivery_longitude,
                    completed=m.delivered_at is not None or m.cancelled_at is not None,
                )
            )

    stops.sort(key=lambda s: s.sequence)
    return DispatchBatchResponse(
        id=batch.id,
        rider_id=batch.rider_id,
        batch_status=batch.batch_status,
        max_capacity=batch.max_capacity,
        current_order_count=batch.current_order_count,
        total_route_distance_km=float(batch.total_route_distance_km),
        estimated_completion_minutes=batch.estimated_completion_minutes,
        estimated_completion_at=batch.estimated_completion_at,
        orders=order_items,
        stops=stops,
        created_at=batch.created_at,
        updated_at=batch.updated_at,
        completed_at=batch.completed_at,
    )


def _build_customer_summary(
    batch: DispatchBatch,
    all_members: list[DispatchBatchOrder],
    own_member: DispatchBatchOrder,
) -> CustomerBatchSummaryResponse:
    active_members = [m for m in all_members if m.is_active]
    active_delivery_sorted = sorted(active_members, key=lambda m: m.delivery_sequence)
    pos = next(
        (i for i, m in enumerate(active_delivery_sorted, start=1) if m.order_id == own_member.order_id),
        0,
    )
    incomplete_seqs: list[int] = []
    for m in active_members:
        if m.picked_up_at is None:
            incomplete_seqs.append(m.pickup_sequence)
        if m.delivered_at is None:
            incomplete_seqs.append(m.delivery_sequence)
    current_stop_seq = min(incomplete_seqs) if incomplete_seqs else own_member.delivery_sequence
    return CustomerBatchSummaryResponse(
        batch_id=batch.id,
        batch_status=batch.batch_status,
        order_id=own_member.order_id,
        current_stop_sequence=current_stop_seq,
        pickup_sequence=own_member.pickup_sequence,
        delivery_sequence=own_member.delivery_sequence,
        delivery_sequence_position=pos,
        active_order_count=len(active_members),
        estimated_completion_minutes=batch.estimated_completion_minutes,
        estimated_completion_at=batch.estimated_completion_at,
    )


def build_batch_tracking_info(db: Session, *, order_id: uuid.UUID) -> dict[str, Any] | None:
    """Return privacy-safe batch info for Part 9 tracking snapshots (no other customer PII)."""
    member = db.scalar(
        select(DispatchBatchOrder)
        .where(DispatchBatchOrder.order_id == order_id)
        .order_by(DispatchBatchOrder.is_active.desc(), DispatchBatchOrder.assigned_at.desc())
        .limit(1)
    )
    if member is None:
        return None
    batch = _load_batch_with_relations(db, member.batch_id)
    if batch is None:
        return None
    summary = _build_customer_summary(batch, list(batch.batch_orders or []), member)
    return summary.model_dump(mode="json")


def list_batches_for_rider(db: Session, *, rider_profile: RiderProfile) -> list[DispatchBatchResponse]:
    batches = db.scalars(
        select(DispatchBatch)
        .where(DispatchBatch.rider_id == rider_profile.id)
        .options(
            selectinload(DispatchBatch.batch_orders)
            .selectinload(DispatchBatchOrder.order)
            .selectinload(Order.restaurant)
        )
        .order_by(DispatchBatch.created_at.desc())
        .limit(20)
    ).all()
    admin_user = db.get(User, rider_profile.user_id)
    assert admin_user is not None
    return [serialize_batch_for_actor(db, batch=b, actor=admin_user) for b in batches]  # type: ignore[misc]


def start_batch_for_rider(
    db: Session,
    *,
    batch_id: uuid.UUID,
    rider_profile: RiderProfile,
    actor: User,
) -> DispatchBatchResponse:
    batch = _load_batch_with_relations(db, batch_id)
    if batch is None:
        raise NotFoundError("Batch not found.")
    if batch.rider_id != rider_profile.id:
        raise ForbiddenError("You can only start your own batch.")
    if batch.batch_status in TERMINAL_BATCH_STATUSES:
        raise ConflictError(f"Cannot start batch in status '{batch.batch_status.value}'.")
    if batch.batch_status == BatchStatus.ASSIGNED:
        batch.batch_status = BatchStatus.PICKUP_IN_PROGRESS
        batch.updated_at = utc_now()
        db.commit()
        db.refresh(batch)
    return serialize_batch_for_actor(db, batch=batch, actor=actor)  # type: ignore[return-value]


def get_batch_detail(
    db: Session,
    *,
    batch_id: uuid.UUID,
    actor: User,
) -> DispatchBatchResponse | CustomerBatchSummaryResponse:
    batch = _load_batch_with_relations(db, batch_id)
    if batch is None:
        raise NotFoundError("Batch not found.")
    return serialize_batch_for_actor(db, batch=batch, actor=actor)
