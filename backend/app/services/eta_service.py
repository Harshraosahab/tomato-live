"""Explainable Haversine-based approximate ETA calculation (no road routing/traffic claims)."""

import math
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config.settings import Settings
from app.models.enums import OrderStatus
from app.models.mixins import utc_now
from app.models.order import Order

EARTH_RADIUS_KM = 6371.0


def _resolve_now(now: datetime | None) -> datetime:
    if now is None:
        return utc_now()
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def haversine_distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS84 coordinates."""
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = (
        math.sin(dp / 2.0) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    )
    a = min(1.0, max(0.0, a))
    return 2.0 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def calculate_order_eta(
    order: Order,
    rider_location: dict[str, Any] | None,
    *,
    settings: Settings,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Estimate approximate travel duration and arrival time for an active order.

    Returns `None` (never a misleading ETA) when:
    - Order is not in an active rider leg (`assigned`, `picked_up`, `in_transit`).
    - Rider GPS coordinates are missing or stale (`location_fresh` is not True).
    - Destination coordinates are unavailable.
    """
    if order.order_status not in (
        OrderStatus.ASSIGNED,
        OrderStatus.PICKED_UP,
        OrderStatus.IN_TRANSIT,
    ):
        return None

    if not rider_location:
        return None
    if not rider_location.get("location_fresh", False):
        return None

    rider_lat = rider_location.get("lat")
    rider_lng = rider_location.get("lng")
    if rider_lat is None or rider_lng is None:
        return None

    if order.order_status == OrderStatus.ASSIGNED:
        if order.restaurant is None:
            return None
        dest_lat = float(order.restaurant.latitude)
        dest_lng = float(order.restaurant.longitude)
        destination_type = "restaurant"
    else:
        dest_lat = float(order.delivery_latitude)
        dest_lng = float(order.delivery_longitude)
        destination_type = "customer"

    now_dt = _resolve_now(now)
    distance_km = haversine_distance_km(
        float(rider_lat), float(rider_lng), dest_lat, dest_lng
    )
    speed_kmh = float(settings.eta_average_speed_kmh)
    raw_minutes = (distance_km / speed_kmh) * 60.0
    estimated_minutes = max(1, math.ceil(raw_minutes)) if distance_km > 0.0 else 1
    estimated_arrival_at = now_dt + timedelta(minutes=estimated_minutes)

    return {
        "destination_type": destination_type,
        "distance_km": round(distance_km, 2),
        "average_speed_kmh": speed_kmh,
        "estimated_minutes": estimated_minutes,
        "estimated_arrival_at": estimated_arrival_at.isoformat(),
        "calculated_at": now_dt.isoformat(),
        "method": "haversine_straight_line_estimate",
        "is_approximate": True,
        "note": "Approximate straight-line estimate using average speed (no live traffic or road routing).",
    }
