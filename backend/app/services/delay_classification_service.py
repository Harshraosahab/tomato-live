"""Evidence-based delivery delay classification using real order, payment, dispatch, and tracking data."""

from datetime import datetime, timezone
from typing import Any

from app.config.settings import Settings
from app.models.enums import OrderStatus, PaymentStatus
from app.models.mixins import utc_now
from app.models.order import Order
from app.schemas.support import DelayCategory, DelayClassificationResult


def _resolve_now(now: datetime | None) -> datetime:
    if now is None:
        return utc_now()
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _elapsed_minutes(since: datetime | None, now_dt: datetime) -> float | None:
    ts = _as_utc(since)
    if ts is None:
        return None
    return max(0.0, (now_dt - ts).total_seconds() / 60.0)


def _latest_transition_time(order: Order, target: OrderStatus) -> datetime | None:
    matches = [
        _as_utc(h.created_at)
        for h in (order.status_history or [])
        if h.new_status == target and h.created_at is not None
    ]
    if not matches:
        return None
    return max(matches)


def classify_delivery_delay(
    order: Order | None,
    *,
    payment_status: str | None,
    dispatch_info: dict[str, Any] | None,
    tracking_snapshot: dict[str, Any] | None,
    settings: Settings,
    now: datetime | None = None,
) -> DelayClassificationResult:
    """Classify possible delay reasons strictly from verifiable backend data.

    Never blames a restaurant or rider unless timestamps or dispatch/tracking evidence
    explicitly support that conclusion. Returns `UNKNOWN` when evidence is missing.
    """
    if order is None:
        return DelayClassificationResult(
            category=DelayCategory.UNKNOWN,
            explanation="Insufficient order information was available to classify any delay.",
            evidence=["No authorized order record was provided."],
            confidence=0.0,
            is_approximate=True,
        )

    now_dt = _resolve_now(now)
    status = order.order_status
    evidence: list[str] = [f"Current order status: {status.value}"]
    if payment_status:
        evidence.append(f"Effective payment status: {payment_status}")

    if status == OrderStatus.DELIVERED:
        return DelayClassificationResult(
            category=DelayCategory.NO_DELAY_DETECTED,
            explanation="This order has already been delivered, so there is no active delivery delay.",
            evidence=evidence,
            confidence=0.95,
            is_approximate=False,
        )
    if status == OrderStatus.CANCELLED:
        return DelayClassificationResult(
            category=DelayCategory.NO_DELAY_DETECTED,
            explanation="This order was cancelled and is no longer awaiting delivery.",
            evidence=evidence,
            confidence=0.95,
            is_approximate=False,
        )

    if status == OrderStatus.PENDING:
        if payment_status != PaymentStatus.SUCCESSFUL.value:
            return DelayClassificationResult(
                category=DelayCategory.PAYMENT_PENDING,
                explanation=(
                    "The order is still awaiting verified successful payment before "
                    "the restaurant can accept it."
                ),
                evidence=evidence,
                confidence=0.92,
                is_approximate=True,
            )
        elapsed = _elapsed_minutes(order.created_at, now_dt)
        if elapsed is None:
            return DelayClassificationResult(
                category=DelayCategory.UNKNOWN,
                explanation="Payment is complete, but order creation timestamp is missing to assess acceptance time.",
                evidence=evidence,
                confidence=0.3,
                is_approximate=True,
            )
        evidence.append(f"Elapsed since order creation: {elapsed:.1f} min (threshold: {settings.delay_acceptance_minutes} min)")
        if elapsed >= settings.delay_acceptance_minutes:
            return DelayClassificationResult(
                category=DelayCategory.RESTAURANT_ACCEPTANCE_DELAY,
                explanation=(
                    f"Payment succeeded, and the order has been awaiting restaurant acceptance "
                    f"for about {int(elapsed)} minutes (above the {settings.delay_acceptance_minutes}-minute threshold)."
                ),
                evidence=evidence,
                confidence=0.82,
                is_approximate=True,
            )
        return DelayClassificationResult(
            category=DelayCategory.NO_DELAY_DETECTED,
            explanation="Payment succeeded and the order is within the normal restaurant acceptance window.",
            evidence=evidence,
            confidence=0.8,
            is_approximate=True,
        )

    if status in (OrderStatus.CONFIRMED, OrderStatus.PREPARING):
        ref_time = (
            _latest_transition_time(order, OrderStatus.CONFIRMED)
            or _latest_transition_time(order, OrderStatus.PREPARING)
            or order.updated_at
            or order.created_at
        )
        elapsed = _elapsed_minutes(ref_time, now_dt)
        if elapsed is None:
            return DelayClassificationResult(
                category=DelayCategory.UNKNOWN,
                explanation="The order is in preparation, but timing history is insufficient to evaluate delay.",
                evidence=evidence,
                confidence=0.3,
                is_approximate=True,
            )
        evidence.append(f"Elapsed in acceptance/preparation: {elapsed:.1f} min (threshold: {settings.delay_preparation_minutes} min)")
        if elapsed >= settings.delay_preparation_minutes:
            return DelayClassificationResult(
                category=DelayCategory.PREPARATION_DELAY,
                explanation=(
                    f"The order has been in restaurant preparation for about {int(elapsed)} minutes "
                    f"(above the {settings.delay_preparation_minutes}-minute threshold)."
                ),
                evidence=evidence,
                confidence=0.78,
                is_approximate=True,
            )
        return DelayClassificationResult(
            category=DelayCategory.NO_DELAY_DETECTED,
            explanation="The order is currently being prepared within the expected preparation window.",
            evidence=evidence,
            confidence=0.8,
            is_approximate=True,
        )

    if status == OrderStatus.READY_FOR_PICKUP:
        ready_time = _latest_transition_time(order, OrderStatus.READY_FOR_PICKUP) or order.updated_at
        elapsed = _elapsed_minutes(ready_time, now_dt)
        rejected_count = int((dispatch_info or {}).get("rejected_offers", 0))
        expired_count = int((dispatch_info or {}).get("expired_offers", 0))
        pending_count = int((dispatch_info or {}).get("pending_offers", 0))
        if dispatch_info is not None:
            evidence.append(
                f"Dispatch offers: {pending_count} pending, {rejected_count} rejected, {expired_count} expired"
            )
        if elapsed is not None:
            evidence.append(
                f"Elapsed since ready for pickup: {elapsed:.1f} min (threshold: {settings.delay_rider_wait_minutes} min)"
            )

        if (elapsed is not None and elapsed >= settings.delay_rider_wait_minutes) or (
            rejected_count + expired_count >= 1
        ):
            reason_parts = []
            if rejected_count + expired_count >= 1:
                reason_parts.append(
                    f"{rejected_count + expired_count} earlier offer(s) were declined or expired"
                )
            if elapsed is not None and elapsed >= settings.delay_rider_wait_minutes:
                reason_parts.append(f"waiting about {int(elapsed)} minutes for a rider")
            return DelayClassificationResult(
                category=DelayCategory.RIDER_ASSIGNMENT_DELAY,
                explanation=(
                    "The order is ready for pickup, but rider assignment is taking longer than usual ("
                    + "; ".join(reason_parts)
                    + ")."
                ),
                evidence=evidence,
                confidence=0.84,
                is_approximate=True,
            )
        if elapsed is None:
            return DelayClassificationResult(
                category=DelayCategory.UNKNOWN,
                explanation="The order is ready for pickup, but the ready timestamp is missing to assess wait duration.",
                evidence=evidence,
                confidence=0.35,
                is_approximate=True,
            )
        return DelayClassificationResult(
            category=DelayCategory.WAITING_FOR_RIDER,
            explanation="The order is ready for pickup and waiting for an available nearby rider to accept.",
            evidence=evidence,
            confidence=0.85,
            is_approximate=True,
        )

    loc_available = bool((tracking_snapshot or {}).get("location_available", False))
    evidence.append(f"Fresh rider GPS available: {loc_available}")

    if status == OrderStatus.ASSIGNED:
        assigned_time = _latest_transition_time(order, OrderStatus.ASSIGNED) or order.updated_at
        elapsed = _elapsed_minutes(assigned_time, now_dt)
        if elapsed is not None:
            evidence.append(
                f"Elapsed since rider assignment: {elapsed:.1f} min (threshold: {settings.delay_rider_pickup_minutes} min)"
            )
        if elapsed is not None and elapsed >= settings.delay_rider_pickup_minutes:
            detail = (
                " Live rider GPS is currently unavailable/stale, so exact progress cannot be confirmed."
                if not loc_available
                else ""
            )
            return DelayClassificationResult(
                category=DelayCategory.RIDER_PICKUP_DELAY,
                explanation=(
                    f"A rider was assigned about {int(elapsed)} minutes ago, and pickup has not "
                    f"been recorded yet (above the {settings.delay_rider_pickup_minutes}-minute threshold).{detail}"
                ),
                evidence=evidence,
                confidence=0.76,
                is_approximate=True,
            )
        if not loc_available:
            return DelayClassificationResult(
                category=DelayCategory.LOCATION_UNAVAILABLE,
                explanation=(
                    "A rider is assigned, but fresh rider GPS location is currently unavailable or stale, "
                    "so live progress and ETA cannot be verified."
                ),
                evidence=evidence,
                confidence=0.72,
                is_approximate=True,
            )
        return DelayClassificationResult(
            category=DelayCategory.NO_DELAY_DETECTED,
            explanation="A rider is assigned and heading for pickup within the expected window.",
            evidence=evidence,
            confidence=0.78,
            is_approximate=True,
        )

    if status in (OrderStatus.PICKED_UP, OrderStatus.IN_TRANSIT):
        pickup_time = (
            _latest_transition_time(order, OrderStatus.PICKED_UP)
            or _latest_transition_time(order, OrderStatus.IN_TRANSIT)
            or order.updated_at
        )
        elapsed = _elapsed_minutes(pickup_time, now_dt)
        if elapsed is not None:
            evidence.append(
                f"Elapsed since pickup: {elapsed:.1f} min (threshold: {settings.delay_in_transit_minutes} min)"
            )
        if not loc_available:
            return DelayClassificationResult(
                category=DelayCategory.LOCATION_UNAVAILABLE,
                explanation=(
                    "The order has been picked up, but fresh rider GPS location is currently unavailable "
                    "or stale, so transit progress and ETA cannot be verified."
                ),
                evidence=evidence,
                confidence=0.72,
                is_approximate=True,
            )
        if elapsed is None:
            return DelayClassificationResult(
                category=DelayCategory.UNKNOWN,
                explanation="The order is in transit, but pickup timestamp is missing to evaluate delay.",
                evidence=evidence,
                confidence=0.35,
                is_approximate=True,
            )
        if elapsed >= settings.delay_in_transit_minutes:
            return DelayClassificationResult(
                category=DelayCategory.IN_TRANSIT_DELAY,
                explanation=(
                    f"The order has been in transit for about {int(elapsed)} minutes since pickup "
                    f"(above the {settings.delay_in_transit_minutes}-minute threshold). "
                    "Exact road/traffic conditions are not integrated."
                ),
                evidence=evidence,
                confidence=0.75,
                is_approximate=True,
            )
        return DelayClassificationResult(
            category=DelayCategory.NO_DELAY_DETECTED,
            explanation="The order is picked up and in transit within the expected delivery window.",
            evidence=evidence,
            confidence=0.8,
            is_approximate=True,
        )

    return DelayClassificationResult(
        category=DelayCategory.UNKNOWN,
        explanation="Insufficient order evidence is available to determine a delay reason.",
        evidence=evidence,
        confidence=0.2,
        is_approximate=True,
    )
