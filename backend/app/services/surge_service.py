"""Part 12 surge-aware dispatch: demand/supply zones, Redis caching, and bounded priority scoring.

Important:
- Changes DISPATCH ASSIGNMENT PRIORITY ONLY — never alters order totals or customer pricing.
- Uses dynamic geographic grid-cell zones derived from real order pickup coordinates
  (no hardcoded city boundaries, no customer private addresses exposed).
- Handles zero supply safely (never divides by zero or emits inf/NaN).
- Never executes Redis/network calls while holding critical PostgreSQL row locks.
"""

import json
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config.settings import Settings
from app.core.logging import get_logger
from app.models.enums import AccountStatus, OrderStatus, PaymentStatus, RiderAvailability
from app.models.mixins import utc_now
from app.models.order import Order
from app.models.rider import RiderProfile
from app.schemas.surge import (
    RiderDispatchPriorityResponse,
    SurgeLevel,
    SurgeMetricsSummaryResponse,
    SurgeZoneMetricsResponse,
)
from app.services.payment_service import compute_effective_payment_status
from app.services.rider_location_service import find_nearby_riders, get_rider_latest_location

logger = get_logger(__name__)

SURGE_CACHE_KEY = "dispatch:surge:zones"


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


def zone_key_for_coords(lat: float, lng: float, radius_km: float) -> tuple[str, float, float]:
    """Map coordinates to a deterministic geographic grid cell sized by `radius_km`.

    Returns `(zone_id, center_lat, center_lng)` rounded for privacy.
    """
    lat_step = max(0.005, float(radius_km) / 111.0)
    cos_lat = max(0.2, math.cos(math.radians(float(lat))))
    lng_step = max(0.005, float(radius_km) / (111.0 * cos_lat))

    lat_idx = math.floor(float(lat) / lat_step)
    lng_idx = math.floor(float(lng) / lng_step)
    center_lat = round((lat_idx + 0.5) * lat_step, 3)
    center_lng = round((lng_idx + 0.5) * lng_step, 3)
    return f"zone_{lat_idx}_{lng_idx}", center_lat, center_lng


def classify_surge_level(
    *,
    demand_count: int,
    available_supply_count: int,
    settings: Settings,
) -> tuple[SurgeLevel, float, float | None, bool, str]:
    """Classify zone surge level and compute bounded priority multiplier.

    Returns `(level, multiplier, ratio, zero_supply, explanation)`.
    Never divides by zero or produces infinite/NaN values.
    """
    max_mult = max(1.0, float(settings.surge_max_priority_multiplier))
    med_t = float(settings.surge_medium_threshold)
    high_t = max(med_t, float(settings.surge_high_threshold))
    crit_t = max(3.0, high_t * 1.5)

    if demand_count < int(settings.surge_min_orders):
        ratio = (
            round(demand_count / available_supply_count, 2)
            if available_supply_count > 0
            else None
        )
        return (
            SurgeLevel.INSUFFICIENT_DATA,
            1.0,
            ratio,
            available_supply_count == 0 and demand_count > 0,
            f"Demand ({demand_count}) is below minimum sample threshold ({settings.surge_min_orders}); default priority applies.",
        )

    if available_supply_count <= 0:
        return (
            SurgeLevel.CRITICAL,
            max_mult,
            None,
            True,
            f"Zero available riders in zone with {demand_count} eligible orders waiting.",
        )

    ratio = round(demand_count / available_supply_count, 2)
    if ratio >= crit_t:
        return (
            SurgeLevel.CRITICAL,
            max_mult,
            ratio,
            False,
            f"Critical demand-to-supply ratio ({ratio} >= {crit_t:.1f}).",
        )
    if ratio >= high_t:
        mult = round(min(max_mult, 1.0 + 0.70 * (max_mult - 1.0)), 3)
        return (
            SurgeLevel.HIGH,
            mult,
            ratio,
            False,
            f"High demand-to-supply ratio ({ratio} >= {high_t:.1f}).",
        )
    if ratio >= med_t:
        mult = round(min(max_mult, 1.0 + 0.35 * (max_mult - 1.0)), 3)
        return (
            SurgeLevel.MEDIUM,
            mult,
            ratio,
            False,
            f"Moderate demand-to-supply ratio ({ratio} >= {med_t:.1f}).",
        )
    return (
        SurgeLevel.NORMAL,
        1.0,
        ratio,
        False,
        f"Demand is balanced relative to available rider supply ({ratio}).",
    )


def compute_dispatch_priority_score(
    *,
    priority_multiplier: float,
    wait_seconds: float,
    settings: Settings,
) -> float:
    """Bounded dispatch priority score combining surge multiplier + waiting-time aging.

    Formula:
        aging_boost = min(2.0, max(0.0, wait_seconds) / max(1.0, SURGE_MAX_WAIT_SECONDS))
        score       = clamp(0.0, 10.0, 1.0 * clamp(1.0, SURGE_MAX_PRIORITY_MULTIPLIER, mult) + aging_boost)

    Because waiting time contributes up to +2.0 regardless of surge zone, lower-demand
    orders gradually overtake newer surge orders and cannot starve indefinitely.
    """
    max_mult = max(1.0, float(settings.surge_max_priority_multiplier))
    safe_mult = max(1.0, min(max_mult, float(priority_multiplier)))
    if not math.isfinite(safe_mult):
        safe_mult = 1.0
    safe_wait = max(0.0, float(wait_seconds)) if math.isfinite(float(wait_seconds)) else 0.0
    aging_boost = min(2.0, safe_wait / max(1.0, float(settings.surge_max_wait_seconds)))
    return round(min(10.0, max(0.0, safe_mult + aging_boost)), 4)


def _count_zone_supply(
    db: Session,
    redis: Redis | None,
    *,
    center_lat: float,
    center_lng: float,
    settings: Settings,
    now_dt: datetime,
) -> tuple[int, int]:
    """Count distinct active riders with fresh GPS inside zone radius: (available, busy)."""
    if redis is None:
        return 0, 0
    try:
        nearby = find_nearby_riders(
            redis,
            lat=center_lat,
            lng=center_lng,
            radius_km=settings.surge_zone_radius_km,
            count=100,
            settings=settings,
            now=now_dt,
        )
    except Exception:
        return 0, 0

    rider_ids: list[uuid.UUID] = []
    seen_str: set[str] = set()
    for r in nearby:
        rid_s = str(r.rider_id)
        if rid_s in seen_str:
            continue
        seen_str.add(rid_s)
        try:
            rider_ids.append(uuid.UUID(rid_s))
        except ValueError:
            continue

    if not rider_ids:
        return 0, 0

    profiles = db.scalars(
        select(RiderProfile)
        .where(RiderProfile.id.in_(rider_ids))
        .options(selectinload(RiderProfile.user))
    ).all()

    avail = 0
    busy = 0
    for p in profiles:
        if p.user is None or p.user.account_status != AccountStatus.ACTIVE:
            continue
        has_cap = int(p.current_active_order_count) < int(p.max_order_capacity)
        if p.availability_status == RiderAvailability.AVAILABLE and has_cap:
            avail += 1
        elif p.availability_status == RiderAvailability.BUSY or not has_cap:
            busy += 1
    return avail, busy


def _read_cached_zones(redis: Redis | None) -> list[SurgeZoneMetricsResponse] | None:
    if redis is None:
        return None
    try:
        raw = redis.get(SURGE_CACHE_KEY)
        if not raw:
            return None
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            return None
        return [
            SurgeZoneMetricsResponse.model_validate({**item, "cached": True})
            for item in parsed
        ]
    except (RedisError, ValueError, TypeError, AttributeError):
        return None


def _write_cached_zones(
    redis: Redis | None,
    zones: list[SurgeZoneMetricsResponse],
    settings: Settings,
) -> None:
    if redis is None:
        return
    try:
        payload = json.dumps([z.model_dump(mode="json") for z in zones], separators=(",", ":"))
        redis.set(SURGE_CACHE_KEY, payload, ex=int(settings.surge_refresh_interval_seconds))
    except (RedisError, AttributeError) as exc:
        logger.warning(
            "Unable to cache surge zone metrics in Redis",
            extra={"error_type": type(exc).__name__},
        )


def compute_surge_zones(
    db: Session,
    redis: Redis | None,
    *,
    settings: Settings,
    now: datetime | None = None,
    use_cache: bool = True,
) -> tuple[list[SurgeZoneMetricsResponse], bool]:
    """Compute or return cached surge metrics per dynamic geographic zone.

    Returns `(zones, from_cache)`. Safe when Redis is unavailable or empty datasets exist.
    """
    if use_cache:
        cached = _read_cached_zones(redis)
        if cached is not None:
            return cached, True

    now_dt = _resolve_now(now)
    cutoff = now_dt - timedelta(minutes=int(settings.surge_lookback_minutes))

    # Demand: eligible paid unassigned READY_FOR_PICKUP orders (deduplicated by order ID).
    candidates = db.scalars(
        select(Order)
        .where(
            Order.order_status == OrderStatus.READY_FOR_PICKUP,
            Order.assigned_rider_id.is_(None),
            Order.updated_at >= cutoff,
        )
        .options(selectinload(Order.restaurant), selectinload(Order.payments))
        .limit(500)
    ).all()

    zones_bucket: dict[str, dict[str, Any]] = {}
    seen_order_ids: set[uuid.UUID] = set()
    for o in candidates:
        if o.id in seen_order_ids or o.restaurant is None:
            continue
        if compute_effective_payment_status(o.payments or []) != PaymentStatus.SUCCESSFUL:
            continue
        seen_order_ids.add(o.id)
        zid, clat, clng = zone_key_for_coords(
            float(o.restaurant.latitude),
            float(o.restaurant.longitude),
            settings.surge_zone_radius_km,
        )
        bucket = zones_bucket.setdefault(
            zid,
            {"center_lat": clat, "center_lng": clng, "demand_count": 0},
        )
        bucket["demand_count"] += 1

    # Release read lock before issuing Redis GEO supply queries.
    db.commit()

    results: list[SurgeZoneMetricsResponse] = []
    for zid, info in sorted(zones_bucket.items()):
        avail, busy = _count_zone_supply(
            db,
            redis,
            center_lat=info["center_lat"],
            center_lng=info["center_lng"],
            settings=settings,
            now_dt=now_dt,
        )
        level, mult, ratio, zero_sup, explanation = classify_surge_level(
            demand_count=info["demand_count"],
            available_supply_count=avail,
            settings=settings,
        )
        results.append(
            SurgeZoneMetricsResponse(
                zone_id=zid,
                center_lat=info["center_lat"],
                center_lng=info["center_lng"],
                radius_km=float(settings.surge_zone_radius_km),
                demand_count=info["demand_count"],
                available_supply_count=avail,
                busy_supply_count=busy,
                demand_to_supply_ratio=ratio,
                zero_supply=zero_sup,
                surge_level=level,
                priority_multiplier=mult,
                explanation=explanation,
                calculated_at=now_dt,
                data_fresh=redis is not None,
                cached=False,
            )
        )

    level_rank = {
        SurgeLevel.CRITICAL: 4,
        SurgeLevel.HIGH: 3,
        SurgeLevel.MEDIUM: 2,
        SurgeLevel.NORMAL: 1,
        SurgeLevel.INSUFFICIENT_DATA: 0,
    }
    results.sort(key=lambda z: (-level_rank[z.surge_level], -z.demand_count, z.zone_id))
    _write_cached_zones(redis, results, settings)
    return results, False


def build_surge_metrics_summary(
    db: Session,
    redis: Redis | None,
    *,
    settings: Settings,
    now: datetime | None = None,
    use_cache: bool = True,
) -> SurgeMetricsSummaryResponse:
    now_dt = _resolve_now(now)
    zones, from_cache = compute_surge_zones(db, redis, settings=settings, now=now_dt, use_cache=use_cache)
    level_counts = {lvl.value: 0 for lvl in SurgeLevel}
    for z in zones:
        level_counts[z.surge_level.value] = level_counts.get(z.surge_level.value, 0) + 1

    level_rank = {
        SurgeLevel.CRITICAL: 4,
        SurgeLevel.HIGH: 3,
        SurgeLevel.MEDIUM: 2,
        SurgeLevel.NORMAL: 1,
        SurgeLevel.INSUFFICIENT_DATA: 0,
    }
    highest = max((z.surge_level for z in zones), key=lambda lv: level_rank[lv], default=SurgeLevel.NORMAL)

    return SurgeMetricsSummaryResponse(
        surge_dispatch_enabled=bool(settings.surge_dispatch_enabled),
        batching_enabled=bool(settings.batching_enabled),
        zone_radius_km=float(settings.surge_zone_radius_km),
        lookback_minutes=int(settings.surge_lookback_minutes),
        min_orders_threshold=int(settings.surge_min_orders),
        medium_threshold=float(settings.surge_medium_threshold),
        high_threshold=float(settings.surge_high_threshold),
        max_priority_multiplier=float(settings.surge_max_priority_multiplier),
        max_wait_seconds=int(settings.surge_max_wait_seconds),
        total_zones=len(zones),
        total_eligible_demand=sum(z.demand_count for z in zones),
        total_available_supply=sum(z.available_supply_count for z in zones),
        highest_surge_level=highest,
        level_counts=level_counts,
        calculated_at=zones[0].calculated_at if zones else now_dt,
        cached=from_cache,
        zones=zones,
    )


def get_rider_dispatch_priority(
    db: Session,
    redis: Redis | None,
    *,
    rider_profile: RiderProfile,
    settings: Settings,
    now: datetime | None = None,
) -> RiderDispatchPriorityResponse:
    """Return safe, privacy-preserving dispatch priority for the rider's current zone."""
    now_dt = _resolve_now(now)
    if not settings.surge_dispatch_enabled:
        return RiderDispatchPriorityResponse(
            surge_dispatch_enabled=False,
            rider_location_available=False,
            explanation="Surge-aware dispatch is currently disabled; standard dispatch priority applies.",
            calculated_at=now_dt,
        )

    loc = None
    if redis is not None:
        try:
            loc = get_rider_latest_location(redis, rider_profile.id, settings=settings, now=now_dt)
        except Exception:
            loc = None

    if not loc or not loc.get("location_fresh"):
        return RiderDispatchPriorityResponse(
            surge_dispatch_enabled=True,
            rider_location_available=False,
            explanation="Share a fresh GPS location update to view your current zone's dispatch priority.",
            calculated_at=now_dt,
        )

    zid, _, _ = zone_key_for_coords(
        float(loc["lat"]),
        float(loc["lng"]),
        settings.surge_zone_radius_km,
    )
    zones, _ = compute_surge_zones(db, redis, settings=settings, now=now_dt)
    match = next((z for z in zones if z.zone_id == zid), None)
    if match is None:
        return RiderDispatchPriorityResponse(
            surge_dispatch_enabled=True,
            rider_location_available=True,
            zone_id=zid,
            surge_level=SurgeLevel.NORMAL,
            priority_multiplier=1.0,
            available_supply_count=None,
            explanation="Normal demand in your current zone.",
            calculated_at=now_dt,
        )
    return RiderDispatchPriorityResponse(
        surge_dispatch_enabled=True,
        rider_location_available=True,
        zone_id=match.zone_id,
        surge_level=match.surge_level,
        priority_multiplier=match.priority_multiplier,
        available_supply_count=match.available_supply_count,
        explanation=match.explanation,
        calculated_at=match.calculated_at,
    )


def prioritize_dispatch_jobs(
    jobs: list[tuple[str, dict[str, str]]],
    *,
    session_factory: Any,
    redis: Redis | None,
    settings: Settings,
    now: datetime | None = None,
) -> list[tuple[str, dict[str, str]]]:
    """Sort fetched dispatch jobs by bounded Surge + SLA priority + waiting-time aging.

    Supports all 4 combinations of `SURGE_DISPATCH_ENABLED` and `SLA_PRIORITY_ENABLED`.
    No-op when both flags are False or `len(jobs) <= 1`.
    """
    if (
        (not settings.surge_dispatch_enabled and not settings.sla_priority_enabled)
        or len(jobs) <= 1
    ):
        return jobs

    from app.services.sla_service import (
        classify_sla_risk,
        compute_combined_priority_score,
        compute_preparation_delay_minutes,
    )

    now_dt = _resolve_now(now)
    db = session_factory()
    try:
        zone_map: dict[str, SurgeZoneMetricsResponse] = {}
        if settings.surge_dispatch_enabled:
            zones, _ = compute_surge_zones(db, redis, settings=settings, now=now_dt)
            zone_map = {z.zone_id: z for z in zones}

        order_ids: list[uuid.UUID] = []
        for _, fields in jobs:
            try:
                order_ids.append(uuid.UUID(str(fields.get("order_id", ""))))
            except ValueError:
                continue

        orders_by_id: dict[uuid.UUID, Order] = {}
        if order_ids:
            rows = db.scalars(
                select(Order)
                .where(Order.id.in_(order_ids))
                .options(selectinload(Order.restaurant))
            ).all()
            orders_by_id = {o.id: o for o in rows}
    except Exception:
        return jobs
    finally:
        db.close()

    def _score_job(item: tuple[str, dict[str, str]]) -> tuple[float, str]:
        msg_id, fields = item
        try:
            oid = uuid.UUID(str(fields.get("order_id", "")))
        except ValueError:
            return (0.0, msg_id)
        order = orders_by_id.get(oid)
        if order is None or order.restaurant is None:
            return (0.0, msg_id)

        mult = 1.0
        if settings.surge_dispatch_enabled:
            zid, _, _ = zone_key_for_coords(
                float(order.restaurant.latitude),
                float(order.restaurant.longitude),
                settings.surge_zone_radius_km,
            )
            zone = zone_map.get(zid)
            mult = zone.priority_multiplier if zone else 1.0

        ref_time = _as_utc(order.updated_at or order.created_at) or now_dt
        wait_sec = max(0.0, (now_dt - ref_time).total_seconds())

        if settings.sla_priority_enabled:
            risk, _, _, _, _ = classify_sla_risk(order, settings=settings, now=now_dt)
            prep_delay = compute_preparation_delay_minutes(order, settings, now=now_dt)
            score = compute_combined_priority_score(
                sla_risk=risk,
                wait_seconds=wait_sec,
                prep_delay_minutes=prep_delay,
                surge_multiplier=mult,
                settings=settings,
            )
        else:
            score = compute_dispatch_priority_score(
                priority_multiplier=mult,
                wait_seconds=wait_sec,
                settings=settings,
            )
        return (-score, msg_id)

    return sorted(jobs, key=_score_job)
