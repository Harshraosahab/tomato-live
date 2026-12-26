"""Allowlisted, authorized backend tools invoked by the AI support engine.

Security invariants:
- Only explicitly allowlisted tool names may run (no arbitrary Python, SQL, or shell).
- Arguments are strictly validated via Pydantic (rejecting extra/unexpected fields).
- Every tool independently enforces actor-scoped order authorization inside PostgreSQL.
- Zero PII (email, phone, full name, password hash), payment secrets, or internal
  queue/stream credentials are ever returned in tool outputs.
"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError
from redis import Redis
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config.settings import Settings
from app.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from app.models.dispatch import DispatchOffer
from app.models.enums import DispatchOfferStatus, OrderStatus
from app.models.order import Order
from app.models.payment import Payment
from app.models.user import User
from app.services.delay_classification_service import classify_delivery_delay
from app.services.order_state_machine import to_external_status
from app.services.payment_service import compute_effective_payment_status
from app.services.tracking_event_service import (
    authorize_order_tracking,
    build_tracking_snapshot,
)

ALLOWED_TOOL_NAMES = frozenset(
    {
        "get_order_status",
        "get_order_tracking",
        "get_payment_status",
        "get_dispatch_status",
        "classify_delivery_delay",
    }
)


class _OrderToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: uuid.UUID


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_order_status",
            "description": "Retrieve the authorized order's current internal/external status, timestamps, and safe status history.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "UUID of the order to inspect."}
                },
                "required": ["order_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_order_tracking",
            "description": "Retrieve the live tracking snapshot, safe rider assignment summary, GPS freshness, and approximate ETA.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "UUID of the order to track."}
                },
                "required": ["order_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_payment_status",
            "description": "Retrieve the effective payment status and attempt count without exposing payment secrets or transaction IDs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "UUID of the order."}
                },
                "required": ["order_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_dispatch_status",
            "description": "Retrieve safe dispatch assignment status and offer counts for an authorized order.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "UUID of the order."}
                },
                "required": ["order_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "classify_delivery_delay",
            "description": "Classify likely delivery delay reasons using actual order, payment, dispatch, and tracking evidence.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "UUID of the order to analyze."}
                },
                "required": ["order_id"],
                "additionalProperties": False,
            },
        },
    },
]


def _load_authorized_order(db: Session, *, order_id: uuid.UUID, actor: User) -> Order:
    # Reuses the tracking role-scoped authorization matrix (ADMIN any, CUSTOMER own else 404,
    # RESTAURANT own else 404, RIDER assigned else 403).
    return authorize_order_tracking(db, order_id=order_id, actor=actor)


def _tool_get_order_status(db: Session, *, order: Order) -> dict[str, Any]:
    del db
    history = [
        {
            "previous_status": h.previous_status.value if h.previous_status else None,
            "new_status": h.new_status.value,
            "created_at": h.created_at.isoformat() if h.created_at else None,
        }
        for h in (order.status_history or [])
    ]
    return {
        "order_id": str(order.id),
        "restaurant_name": order.restaurant.name if order.restaurant else None,
        "order_status": order.order_status.value,
        "external_status": to_external_status(order.order_status).value,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "updated_at": order.updated_at.isoformat() if order.updated_at else None,
        "status_history": history,
    }


def _tool_get_order_tracking(
    db: Session,
    redis: Redis | None,
    *,
    order: Order,
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, Any]:
    snapshot = build_tracking_snapshot(
        db, redis, order_id=order.id, settings=settings, now=now
    )
    loc = snapshot.rider_location
    safe_loc = (
        {
            "location_fresh": bool(loc.get("location_fresh", False)),
            "is_stale": bool(loc.get("is_stale", True)),
            "last_seen_at": loc.get("last_seen_at"),
            "age_seconds": loc.get("age_seconds"),
            "presence_status": loc.get("presence_status"),
        }
        if isinstance(loc, dict)
        else None
    )
    return {
        "order_id": str(snapshot.order_id),
        "order_status": snapshot.order_status.value,
        "external_status": snapshot.external_status.value,
        "assigned_rider": (
            {
                "rider_id": str(snapshot.assigned_rider.rider_id)[:8],
                "vehicle_type": snapshot.assigned_rider.vehicle_type.value,
            }
            if snapshot.assigned_rider
            else None
        ),
        "location_available": snapshot.location_available,
        "rider_location_summary": safe_loc,
        "eta": snapshot.eta,
        "is_terminal": snapshot.is_terminal,
    }


def _tool_get_payment_status(db: Session, *, order: Order) -> dict[str, Any]:
    payments = db.scalars(select(Payment).where(Payment.order_id == order.id)).all()
    effective = compute_effective_payment_status(payments)
    return {
        "order_id": str(order.id),
        "effective_payment_status": effective.value,
        "attempt_count": len(payments),
    }


def _tool_get_dispatch_status(db: Session, *, order: Order) -> dict[str, Any]:
    offers = db.scalars(
        select(DispatchOffer).where(DispatchOffer.order_id == order.id)
    ).all()
    counts = {
        "pending_offers": sum(1 for o in offers if o.offer_status == DispatchOfferStatus.PENDING),
        "accepted_offers": sum(1 for o in offers if o.offer_status == DispatchOfferStatus.ACCEPTED),
        "rejected_offers": sum(1 for o in offers if o.offer_status == DispatchOfferStatus.REJECTED),
        "expired_offers": sum(1 for o in offers if o.offer_status == DispatchOfferStatus.EXPIRED),
    }
    rider_assigned = order.assigned_rider_id is not None
    if rider_assigned:
        dispatch_state = "assigned"
    elif order.order_status == OrderStatus.READY_FOR_PICKUP:
        dispatch_state = "awaiting_rider_acceptance" if counts["pending_offers"] > 0 else "searching_for_rider"
    elif order.order_status in (OrderStatus.PENDING, OrderStatus.CONFIRMED, OrderStatus.PREPARING):
        dispatch_state = "not_dispatched_yet"
    else:
        dispatch_state = "completed_or_cancelled"

    return {
        "order_id": str(order.id),
        "rider_assigned": rider_assigned,
        "dispatch_state": dispatch_state,
        **counts,
    }


def _tool_classify_delay(
    db: Session,
    redis: Redis | None,
    *,
    order: Order,
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, Any]:
    pay = _tool_get_payment_status(db, order=order)
    disp = _tool_get_dispatch_status(db, order=order)
    track = _tool_get_order_tracking(db, redis, order=order, settings=settings, now=now)
    result = classify_delivery_delay(
        order,
        payment_status=pay["effective_payment_status"],
        dispatch_info=disp,
        tracking_snapshot=track,
        settings=settings,
        now=now,
    )
    return result.model_dump(mode="json")


def execute_support_tool(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    db: Session,
    redis: Redis | None,
    actor: User,
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate allowlist, arguments, and authorization, then execute one support tool."""
    if tool_name not in ALLOWED_TOOL_NAMES:
        raise ForbiddenError(f"Tool '{tool_name}' is not permitted.")

    if not isinstance(arguments, dict):
        raise BadRequestError("Tool arguments must be a JSON object.")

    try:
        parsed = _OrderToolArgs.model_validate(arguments)
    except ValidationError as exc:
        raise BadRequestError("Invalid tool arguments.") from exc

    # Enforce authorization inside every tool call (never trust model-supplied IDs).
    order = _load_authorized_order(db, order_id=parsed.order_id, actor=actor)

    if tool_name == "get_order_status":
        return _tool_get_order_status(db, order=order)
    if tool_name == "get_order_tracking":
        return _tool_get_order_tracking(db, redis, order=order, settings=settings, now=now)
    if tool_name == "get_payment_status":
        return _tool_get_payment_status(db, order=order)
    if tool_name == "get_dispatch_status":
        return _tool_get_dispatch_status(db, order=order)
    if tool_name == "classify_delivery_delay":
        return _tool_classify_delay(db, redis, order=order, settings=settings, now=now)

    raise ForbiddenError(f"Tool '{tool_name}' is not permitted.")


def run_grounded_order_tools(
    *,
    order_id: uuid.UUID,
    db: Session,
    redis: Redis | None,
    actor: User,
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, dict[str, Any]]:
    """Run all five allowlisted read-only tools for a single authorized order."""
    args = {"order_id": str(order_id)}
    results: dict[str, dict[str, Any]] = {}
    for name in (
        "get_order_status",
        "get_order_tracking",
        "get_payment_status",
        "get_dispatch_status",
        "classify_delivery_delay",
    ):
        results[name] = execute_support_tool(
            name,
            args,
            db=db,
            redis=redis,
            actor=actor,
            settings=settings,
            now=now,
        )
    return results
