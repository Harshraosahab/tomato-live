"""Part 14 SLA-aware priority dispatch: deadline fallback, risk classification, and bounded scoring.

Important:
- Changes DISPATCH PRIORITY ONLY — never modifies customer totals, delivery fees, or payments.
- Zero schema migrations required: derives UTC-aware legacy fallback deadline from
  `Order.created_at + SLA_DEFAULT_PREPARATION_MINUTES + SLA_DEFAULT_DELIVERY_MINUTES`.
- Never fabricates an SLA breach when timestamp data is missing (`UNKNOWN`).
- Scores are strictly finite and bounded (no NaN / infinity).
"""

import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from redis import Redis
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config.settings import Settings
from app.models.batch import DispatchBatchOrder
from app.models.enums import OrderStatus, PaymentStatus
from app.models.mixins import utc_now
from app.models.order import Order
from app.schemas.sla import (
    PaginatedSlaOrdersResponse,
    SlaMetricsSummaryResponse,
    SlaOrderSummaryResponse,
    SlaRiskLevel,
)
from app.schemas.surge import SurgeLevel
from app.services.order_state_machine import to_external_status
from app.services.payment_service import compute_effective_payment_status

TERMINAL_ORDER_STATUSES = frozenset({OrderStatus.DELIVERED, OrderStatus.CANCELLED})

_SLA_BOOST_FRACTION: dict[SlaRiskLevel, float] = {
    SlaRiskLevel.NORMAL: 0.0,
    SlaRiskLevel.MEDIUM: 0.25,
    SlaRiskLevel.HIGH: 0.55,
    SlaRiskLevel.CRITICAL: 0.80,
    SlaRiskLevel.BREACHED: 0.90,
    SlaRiskLevel.UNKNOWN: 0.0,
    SlaRiskLevel.NOT_APPLICABLE: 0.0,
}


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


def compute_sla_deadline(order: Order | None, settings: Settings) -> datetime | None:
    """Compute UTC-aware SLA deadline using configured prep + delivery durations.

    Returns `None` when `order` or `created_at` is missing (never fabricates a deadline).
    """
    if order is None:
        return None
    created = _as_utc(order.created_at)
    if created is None:
        return None
    total_minutes = int(settings.sla_default_preparation_minutes) + int(
        settings.sla_default_delivery_minutes
    )
    return created + timedelta(minutes=total_minutes)


def compute_preparation_delay_minutes(
    order: Order | None,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> float:
    """Return estimated excess preparation minutes when reliable timestamps exist."""
    if order is None or order.order_status in TERMINAL_ORDER_STATUSES:
        return 0.0
    if order.order_status not in (OrderStatus.CONFIRMED, OrderStatus.PREPARING):
        return 0.0
    now_dt = _resolve_now(now)
    ref = _as_utc(order.updated_at or order.created_at)
    if ref is None:
        return 0.0
    elapsed_min = max(0.0, (now_dt - ref).total_seconds() / 60.0)
    excess = elapsed_min - float(settings.sla_default_preparation_minutes)
    return round(max(0.0, excess), 2)


def classify_sla_risk(
    order: Order | None,
    *,
    settings: Settings,
    now: datetime | None = None,
    sla_deadline: datetime | None = None,
) -> tuple[SlaRiskLevel, datetime | None, int | None, int, str]:
    """Classify order SLA risk.

    Returns `(risk_level, deadline, remaining_seconds, overdue_seconds, explanation)`.
    """
    if order is None:
        return (
            SlaRiskLevel.UNKNOWN,
            None,
            None,
            0,
            "Order data missing; SLA status is unknown.",
        )

    if order.order_status in TERMINAL_ORDER_STATUSES:
        return (
            SlaRiskLevel.NOT_APPLICABLE,
            None,
            None,
            0,
            f"Order is {order.order_status.value}; SLA risk no longer applies.",
        )

    deadline = _as_utc(sla_deadline) if sla_deadline is not None else compute_sla_deadline(order, settings)
    if deadline is None:
        return (
            SlaRiskLevel.UNKNOWN,
            None,
            None,
            0,
            "Order creation timestamp is unavailable; SLA deadline cannot be determined.",
        )

    now_dt = _resolve_now(now)
    remaining = int((deadline - now_dt).total_seconds())
    if remaining <= 0:
        overdue = abs(remaining)
        return (
            SlaRiskLevel.BREACHED,
            deadline,
            remaining,
            overdue,
            f"Order is approximately {max(1, math.ceil(overdue / 60))} minute(s) past its SLA deadline.",
        )

    crit_s = int(settings.sla_critical_threshold_minutes) * 60
    high_s = max(crit_s, int(settings.sla_high_threshold_minutes) * 60)
    med_s = max(high_s, int(settings.sla_medium_threshold_minutes) * 60)

    if remaining <= crit_s:
        return (
            SlaRiskLevel.CRITICAL,
            deadline,
            remaining,
            0,
            f"SLA deadline is imminent (~{max(1, math.ceil(remaining / 60))} min remaining).",
        )
    if remaining <= high_s:
        return (
            SlaRiskLevel.HIGH,
            deadline,
            remaining,
            0,
            f"High risk of missing SLA (~{math.ceil(remaining / 60)} min remaining).",
        )
    if remaining <= med_s:
        return (
            SlaRiskLevel.MEDIUM,
            deadline,
            remaining,
            0,
            f"Approaching SLA deadline (~{math.ceil(remaining / 60)} min remaining).",
        )
    return (
        SlaRiskLevel.NORMAL,
        deadline,
        remaining,
        0,
        f"Within expected SLA window (~{math.ceil(remaining / 60)} min remaining).",
    )


def compute_combined_priority_score(
    *,
    sla_risk: SlaRiskLevel,
    wait_seconds: float,
    prep_delay_minutes: float = 0.0,
    surge_multiplier: float = 1.0,
    settings: Settings,
) -> float:
    """Deterministic, finite, bounded combined dispatch priority score.

    Formula:
        surge_component = clamp(1.0, SURGE_MAX_PRIORITY_MULTIPLIER, surge_multiplier)
                          if SURGE_DISPATCH_ENABLED else 1.0
        sla_component   = SLA_MAX_PRIORITY_BOOST * _SLA_BOOST_FRACTION[sla_risk]
                          + min(0.10 * SLA_MAX_PRIORITY_BOOST, (prep_delay_minutes / 30) * 0.10 * SLA_MAX_PRIORITY_BOOST)
                          if SLA_PRIORITY_ENABLED else 0.0
        aging_boost     = min(2.0, max(0.0, wait_seconds) / max(1.0, SURGE_MAX_WAIT_SECONDS))
        score           = clamp(0.0, 25.0, surge_component + sla_component + aging_boost)

    Note: BREACHED receives 0.90x (not unbounded) so aging orders in other zones cannot starve.
    """
    max_surge = max(1.0, float(settings.surge_max_priority_multiplier))
    safe_surge = float(surge_multiplier) if math.isfinite(float(surge_multiplier)) else 1.0
    surge_component = (
        max(1.0, min(max_surge, safe_surge)) if settings.surge_dispatch_enabled else 1.0
    )

    sla_component = 0.0
    if settings.sla_priority_enabled:
        max_boost = max(0.5, float(settings.sla_max_priority_boost))
        base_frac = _SLA_BOOST_FRACTION.get(sla_risk, 0.0)
        safe_prep = max(0.0, float(prep_delay_minutes)) if math.isfinite(float(prep_delay_minutes)) else 0.0
        prep_cap = 0.10 * max_boost
        prep_boost = min(prep_cap, (safe_prep / 30.0) * prep_cap)
        sla_component = min(max_boost, max_boost * base_frac + prep_boost)

    safe_wait = max(0.0, float(wait_seconds)) if math.isfinite(float(wait_seconds)) else 0.0
    aging_boost = min(2.0, safe_wait / max(1.0, float(settings.surge_max_wait_seconds)))

    total = surge_component + sla_component + aging_boost
    return round(min(25.0, max(0.0, total)), 4)


def check_batch_sla_compatibility(
    orders: list[Order],
    *,
    estimated_route_minutes: int,
    settings: Settings,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Ensure a candidate batch's approximate route duration does not predictably breach SLA.

    No-op (`True`) when `SLA_PRIORITY_ENABLED=false`.
    """
    if not settings.sla_priority_enabled:
        return True, "sla_check_disabled"

    now_dt = _resolve_now(now)
    projected_done = now_dt + timedelta(minutes=max(1, int(estimated_route_minutes)))
    for o in orders:
        deadline = compute_sla_deadline(o, settings)
        if deadline is None:
            continue
        # Reject batching if projected route finishes past this order's SLA deadline.
        if projected_done > deadline:
            return False, f"sla_violation_projected:{o.id}"
    return True, "sla_compatible"


def _dispatch_state_for_order(order: Order, is_batched: bool) -> str:
    if order.order_status in TERMINAL_ORDER_STATUSES:
        return "completed_or_cancelled"
    if is_batched:
        return "batched"
    if order.assigned_rider_id is not None:
        return "assigned"
    return "pending_dispatch"


def build_sla_order_summary(
    order: Order,
    *,
    is_batched: bool,
    surge_level: SurgeLevel,
    surge_multiplier: float,
    settings: Settings,
    now: datetime | None = None,
) -> SlaOrderSummaryResponse:
    now_dt = _resolve_now(now)
    risk, deadline, remaining, overdue, explanation = classify_sla_risk(
        order, settings=settings, now=now_dt
    )
    prep_delay = compute_preparation_delay_minutes(order, settings, now=now_dt)
    ref_time = _as_utc(order.updated_at or order.created_at) or now_dt
    wait_sec = max(0.0, (now_dt - ref_time).total_seconds())
    score = compute_combined_priority_score(
        sla_risk=risk,
        wait_seconds=wait_sec,
        prep_delay_minutes=prep_delay,
        surge_multiplier=surge_multiplier,
        settings=settings,
    )
    return SlaOrderSummaryResponse(
        order_id=order.id,
        order_status=order.order_status,
        external_status=to_external_status(order.order_status),
        dispatch_state=_dispatch_state_for_order(order, is_batched),
        is_batched=is_batched,
        sla_deadline=deadline,
        remaining_seconds=remaining,
        overdue_seconds=overdue,
        sla_risk_level=risk,
        preparation_delay_minutes=prep_delay,
        surge_level=surge_level,
        priority_score=score,
        explanation=explanation,
    )


def _load_active_sla_summaries(
    db: Session,
    redis: Redis | None,
    *,
    settings: Settings,
    now: datetime | None = None,
    limit: int = 200,
) -> list[SlaOrderSummaryResponse]:
    now_dt = _resolve_now(now)
    orders = db.scalars(
        select(Order)
        .where(Order.order_status.notin_(tuple(TERMINAL_ORDER_STATUSES)))
        .options(selectinload(Order.restaurant), selectinload(Order.payments))
        .order_by(Order.created_at.asc())
        .limit(limit)
    ).all()
    if not orders:
        return []

    order_ids = [o.id for o in orders]
    batched_ids = set(
        db.scalars(
            select(DispatchBatchOrder.order_id).where(
                DispatchBatchOrder.order_id.in_(order_ids),
                DispatchBatchOrder.is_active.is_(True),
            )
        ).all()
    )

    from app.services.surge_service import compute_surge_zones, zone_key_for_coords

    zone_map: dict[str, Any] = {}
    if settings.surge_dispatch_enabled:
        zones, _ = compute_surge_zones(db, redis, settings=settings, now=now_dt)
        zone_map = {z.zone_id: z for z in zones}

    summaries: list[SlaOrderSummaryResponse] = []
    for o in orders:
        # Exclude unpaid pending orders from SLA dispatch metrics.
        if (
            o.order_status == OrderStatus.PENDING
            and compute_effective_payment_status(o.payments or []) != PaymentStatus.SUCCESSFUL
        ):
            continue
        surge_level = SurgeLevel.NORMAL
        surge_mult = 1.0
        if o.restaurant is not None and zone_map:
            zid, _, _ = zone_key_for_coords(
                float(o.restaurant.latitude),
                float(o.restaurant.longitude),
                settings.surge_zone_radius_km,
            )
            z = zone_map.get(zid)
            if z is not None:
                surge_level = z.surge_level
                surge_mult = z.priority_multiplier
        summaries.append(
            build_sla_order_summary(
                o,
                is_batched=o.id in batched_ids,
                surge_level=surge_level,
                surge_multiplier=surge_mult,
                settings=settings,
                now=now_dt,
            )
        )

    summaries.sort(key=lambda item: (-item.priority_score, str(item.order_id)))
    return summaries


def build_sla_metrics_summary(
    db: Session,
    redis: Redis | None,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> SlaMetricsSummaryResponse:
    now_dt = _resolve_now(now)
    items = _load_active_sla_summaries(db, redis, settings=settings, now=now_dt)
    risk_counts = {lvl.value: 0 for lvl in SlaRiskLevel}
    remaining_vals: list[int] = []
    for item in items:
        risk_counts[item.sla_risk_level.value] = risk_counts.get(item.sla_risk_level.value, 0) + 1
        if item.remaining_seconds is not None:
            remaining_vals.append(item.remaining_seconds)

    at_risk = (
        risk_counts[SlaRiskLevel.HIGH.value]
        + risk_counts[SlaRiskLevel.CRITICAL.value]
        + risk_counts[SlaRiskLevel.BREACHED.value]
    )
    avg_rem = round(sum(remaining_vals) / len(remaining_vals), 1) if remaining_vals else None
    return SlaMetricsSummaryResponse(
        sla_priority_enabled=bool(settings.sla_priority_enabled),
        surge_dispatch_enabled=bool(settings.surge_dispatch_enabled),
        batching_enabled=bool(settings.batching_enabled),
        eligible_order_count=len(items),
        at_risk_count=at_risk,
        risk_counts=risk_counts,
        avg_remaining_seconds=avg_rem,
        calculated_at=now_dt,
        orders=items[:25],
    )


def list_sla_orders_paginated(
    db: Session,
    redis: Redis | None,
    *,
    settings: Settings,
    page: int = 1,
    page_size: int = 20,
    now: datetime | None = None,
) -> PaginatedSlaOrdersResponse:
    items = _load_active_sla_summaries(db, redis, settings=settings, now=now)
    total = len(items)
    start = (page - 1) * page_size
    page_items = items[start : start + page_size]
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 0
    return PaginatedSlaOrdersResponse(
        items=page_items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )
