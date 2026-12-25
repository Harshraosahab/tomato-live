"""Transactional order creation, idempotency, retrieval, and state-machine service."""

import hashlib
import json
import math
import uuid
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.constants import DEFAULT_DELIVERY_FEE
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.logging import get_logger
from app.models.enums import (
    OrderStatus,
    PaymentStatus,
    RestaurantOperatingStatus,
    UserRole,
)
from app.models.idempotency import IdempotencyRecord
from app.models.mixins import utc_now
from app.models.order import Order, OrderItem, OrderStatusHistory
from app.models.payment import Payment
from app.models.restaurant import MenuItem, Restaurant
from app.models.user import User
from app.schemas.order import (
    OrderCreateRequest,
    OrderDetailResponse,
    OrderItemResponse,
    OrderStatusHistoryResponse,
    PaginatedOrdersResponse,
)
from app.services.order_state_machine import can_transition, get_allowed_next_statuses
from app.services.payment_service import compute_effective_payment_status

logger = get_logger(__name__)

TWO_PLACES = Decimal("0.01")
CREATE_ORDER_OPERATION = "POST:/api/orders"


def _round_money(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _aggregate_items(payload: OrderCreateRequest) -> dict[uuid.UUID, int]:
    """Merge duplicate menu_item_id entries deterministically."""
    totals: dict[uuid.UUID, int] = defaultdict(int)
    for item in payload.items:
        totals[item.menu_item_id] += item.quantity
    return dict(sorted(totals.items(), key=lambda pair: str(pair[0])))


def compute_request_fingerprint(
    payload: OrderCreateRequest,
    aggregated_items: dict[uuid.UUID, int],
) -> str:
    """Compute a deterministic SHA-256 fingerprint for idempotency verification."""
    canonical_data = {
        "operation": CREATE_ORDER_OPERATION,
        "restaurant_id": str(payload.restaurant_id),
        "items": [
            {"menu_item_id": str(item_id), "quantity": qty}
            for item_id, qty in aggregated_items.items()
        ],
        "delivery_address": payload.delivery_address.strip(),
        "delivery_latitude": str(payload.delivery_latitude.normalize()),
        "delivery_longitude": str(payload.delivery_longitude.normalize()),
    }
    serialized = json.dumps(canonical_data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _serialize_order(order: Order, *, include_history: bool = True) -> OrderDetailResponse:
    item_responses = [
        OrderItemResponse(
            id=oi.id,
            order_id=oi.order_id,
            menu_item_id=oi.menu_item_id,
            menu_item_name=oi.menu_item.name if oi.menu_item is not None else None,
            quantity=oi.quantity,
            unit_price=_round_money(oi.unit_price),
            item_subtotal=_round_money(oi.item_subtotal),
        )
        for oi in order.items
    ]

    history_responses = (
        [OrderStatusHistoryResponse.model_validate(h) for h in order.status_history]
        if include_history
        else []
    )

    return OrderDetailResponse(
        id=order.id,
        status=order.order_status,
        order_status=order.order_status,
        payment_status=compute_effective_payment_status(list(order.payments)),
        customer_user_id=order.customer_user_id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant.name if order.restaurant is not None else "",
        assigned_rider_id=order.assigned_rider_id,
        subtotal=_round_money(order.subtotal),
        delivery_fee=_round_money(order.delivery_fee),
        total=_round_money(order.total),
        delivery_address=order.delivery_address,
        delivery_latitude=order.delivery_latitude,
        delivery_longitude=order.delivery_longitude,
        items=item_responses,
        status_history=history_responses,
        allowed_next_statuses=get_allowed_next_statuses(order.order_status),
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


def _load_order_with_relations(db: Session, order_id: uuid.UUID) -> Order | None:
    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(
            selectinload(Order.restaurant),
            selectinload(Order.items).selectinload(OrderItem.menu_item),
            selectinload(Order.status_history),
            selectinload(Order.payments),
        )
    )
    return db.scalar(stmt)


def _lookup_existing_idempotency(
    db: Session,
    user_id: uuid.UUID,
    idempotency_key: str,
    request_fingerprint: str,
) -> OrderDetailResponse | None:
    record = db.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.user_id == user_id,
            IdempotencyRecord.idempotency_key == idempotency_key,
        )
    )
    if record is None:
        return None
    if record.request_fingerprint != request_fingerprint:
        raise ConflictError(
            "Idempotency-Key was already used with a different request payload."
        )
    if record.stored_response is not None:
        return OrderDetailResponse.model_validate(record.stored_response)
    raise ConflictError("An identical order request is currently being processed.")


def create_order_idempotent(
    db: Session,
    *,
    customer: User,
    payload: OrderCreateRequest,
    idempotency_key: str,
) -> tuple[OrderDetailResponse, bool]:
    """Create an order atomically with database-backed per-user idempotency.

    Returns (OrderDetailResponse, is_replay).
    """
    cleaned_key = idempotency_key.strip()
    if not cleaned_key or len(cleaned_key) > 128:
        raise BadRequestError(
            "A valid Idempotency-Key header (1-128 characters) is required."
        )

    aggregated_items = _aggregate_items(payload)
    fingerprint = compute_request_fingerprint(payload, aggregated_items)

    # Fast-path check before executing creation logic.
    replay = _lookup_existing_idempotency(db, customer.id, cleaned_key, fingerprint)
    if replay is not None:
        return replay, True

    # Validate restaurant existence and availability.
    restaurant = db.get(Restaurant, payload.restaurant_id)
    if restaurant is None:
        raise NotFoundError("Restaurant not found.")
    if restaurant.operating_status != RestaurantOperatingStatus.OPEN:
        raise ConflictError("Restaurant is currently unavailable for ordering.")

    # Load all requested menu items from DB (authoritative pricing).
    requested_ids = list(aggregated_items.keys())
    menu_rows = db.scalars(
        select(MenuItem).where(MenuItem.id.in_(requested_ids))
    ).all()
    menu_by_id = {row.id: row for row in menu_rows}

    missing_ids = [str(mid) for mid in requested_ids if mid not in menu_by_id]
    if missing_ids:
        raise NotFoundError(
            "One or more menu items were not found.",
            details=[{"field": "items", "message": f"Missing item IDs: {', '.join(missing_ids)}"}],
        )

    order_items: list[OrderItem] = []
    subtotal = Decimal("0.00")

    for menu_item_id, quantity in aggregated_items.items():
        menu_item = menu_by_id[menu_item_id]
        if menu_item.restaurant_id != restaurant.id:
            raise BadRequestError(
                "All menu items must belong to the selected restaurant.",
                details=[{"field": "items", "message": f"Item {menu_item.id} belongs to another restaurant."}],
            )
        if not menu_item.is_available:
            raise ConflictError(
                f"Menu item '{menu_item.name}' is currently unavailable."
            )

        unit_price = _round_money(menu_item.price)
        item_subtotal = _round_money(unit_price * Decimal(quantity))
        subtotal += item_subtotal
        order_items.append(
            OrderItem(
                menu_item_id=menu_item.id,
                quantity=quantity,
                unit_price=unit_price,
                item_subtotal=item_subtotal,
            )
        )

    subtotal = _round_money(subtotal)
    delivery_fee = _round_money(DEFAULT_DELIVERY_FEE)
    total = _round_money(subtotal + delivery_fee)

    now = utc_now()
    order = Order(
        customer_user_id=customer.id,
        restaurant_id=restaurant.id,
        assigned_rider_id=None,
        order_status=OrderStatus.PENDING,
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        total=total,
        delivery_address=payload.delivery_address.strip(),
        delivery_latitude=payload.delivery_latitude,
        delivery_longitude=payload.delivery_longitude,
        idempotency_key=cleaned_key,
        created_at=now,
        updated_at=now,
    )
    order.items = order_items

    initial_history = OrderStatusHistory(
        previous_status=None,
        new_status=OrderStatus.PENDING,
        changed_by_user_id=customer.id,
        created_at=now,
    )
    order.status_history = [initial_history]

    try:
        db.add(order)
        db.flush()

        # Reload relations cleanly to serialize the canonical stored response.
        loaded = _load_order_with_relations(db, order.id)
        assert loaded is not None
        response = _serialize_order(loaded, include_history=True)

        idem_record = IdempotencyRecord(
            idempotency_key=cleaned_key,
            user_id=customer.id,
            request_fingerprint=fingerprint,
            stored_response=response.model_dump(mode="json"),
            created_at=now,
        )
        db.add(idem_record)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # Race condition handler: the winning transaction already committed.
        winner = _lookup_existing_idempotency(db, customer.id, cleaned_key, fingerprint)
        if winner is not None:
            return winner, True
        raise ConflictError("Duplicate order request conflict.") from exc

    logger.info(
        "Order created",
        extra={
            "order_id": str(response.id),
            "customer_id": str(customer.id),
            "restaurant_id": str(restaurant.id),
            "total": str(response.total),
        },
    )
    return response, False


def list_orders_for_user(
    db: Session,
    *,
    user: User,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedOrdersResponse:
    """List orders scoped strictly by authenticated user role and ownership."""
    if user.role == UserRole.RIDER:
        raise ForbiddenError("Riders cannot list unrelated customer or restaurant orders.")

    conditions = []
    if user.role == UserRole.CUSTOMER:
        conditions.append(Order.customer_user_id == user.id)
    elif user.role == UserRole.RESTAURANT:
        owned_restaurant_ids = select(Restaurant.id).where(
            Restaurant.owner_user_id == user.id
        )
        conditions.append(Order.restaurant_id.in_(owned_restaurant_ids))
    # ADMIN may view all orders.

    total = db.scalar(select(func.count(Order.id)).where(*conditions)) or 0
    rows = db.scalars(
        select(Order)
        .where(*conditions)
        .options(
            selectinload(Order.restaurant),
            selectinload(Order.items).selectinload(OrderItem.menu_item),
            selectinload(Order.status_history),
            selectinload(Order.payments),
        )
        .order_by(Order.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedOrdersResponse(
        items=[_serialize_order(o, include_history=True) for o in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, math.ceil(total / page_size)) if total > 0 else 0,
    )


def get_order_detail_for_user(
    db: Session,
    *,
    order_id: uuid.UUID,
    user: User,
) -> OrderDetailResponse:
    """Return full order details only if the user is authorized to view it.

    Returns HTTP 404 for inaccessible orders to avoid leaking existence.
    """
    if user.role == UserRole.RIDER:
        raise NotFoundError("Order not found.")

    order = _load_order_with_relations(db, order_id)
    if order is None:
        raise NotFoundError("Order not found.")

    if user.role == UserRole.CUSTOMER and order.customer_user_id != user.id:
        raise NotFoundError("Order not found.")
    if user.role == UserRole.RESTAURANT and order.restaurant.owner_user_id != user.id:
        raise NotFoundError("Order not found.")

    return _serialize_order(order, include_history=True)


def transition_order_status(
    db: Session,
    *,
    order_id: uuid.UUID,
    target_status: OrderStatus,
    actor: User,
) -> OrderDetailResponse:
    """Validate and atomically transition an order's status with audit history."""
    if actor.role not in (UserRole.RESTAURANT, UserRole.ADMIN):
        raise ForbiddenError("You do not have permission to update order status.")

    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.restaurant))
    )
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()

    order = db.scalar(stmt)
    if order is None:
        raise NotFoundError("Order not found.")

    if actor.role == UserRole.RESTAURANT and order.restaurant.owner_user_id != actor.id:
        raise NotFoundError("Order not found.")

    current_status = order.order_status
    if not can_transition(current_status, target_status):
        raise ConflictError(
            f"Invalid order status transition from '{current_status.value}' to '{target_status.value}'."
        )

    # Mandatory challenge rule: only accept/confirm an order after payment succeeds.
    if target_status == OrderStatus.CONFIRMED:
        paid = db.scalar(
            select(Payment.id).where(
                Payment.order_id == order.id,
                Payment.payment_status == PaymentStatus.SUCCESSFUL,
            )
        )
        if paid is None:
            raise ConflictError(
                "Order cannot be accepted/confirmed until payment succeeds."
            )

    now = utc_now()
    # Conditional atomic UPDATE protects against concurrent conflicting status updates
    # on both PostgreSQL and SQLite dialects.
    result = db.execute(
        update(Order)
        .where(Order.id == order.id, Order.order_status == current_status)
        .values(order_status=target_status, updated_at=now)
    )
    if result.rowcount != 1:
        db.rollback()
        raise ConflictError(
            "Order status was modified concurrently. Please refresh and retry."
        )

    history_entry = OrderStatusHistory(
        order_id=order.id,
        previous_status=current_status,
        new_status=target_status,
        changed_by_user_id=actor.id,
        created_at=now,
    )
    db.add(history_entry)
    db.commit()

    logger.info(
        "Order status updated",
        extra={
            "order_id": str(order.id),
            "previous_status": current_status.value,
            "new_status": target_status.value,
            "actor_id": str(actor.id),
            "actor_role": actor.role.value,
        },
    )

    db.expire_all()
    refreshed = _load_order_with_relations(db, order_id)
    assert refreshed is not None
    return _serialize_order(refreshed, include_history=True)
