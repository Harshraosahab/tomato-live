"""Pydantic v2 schemas for Part 7 background dispatch offers and actions."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel

from app.models.enums import DispatchOfferStatus, ExternalOrderStatus, OrderStatus


class RiderOfferItem(BaseModel):
    """Single offer returned by GET /api/riders/{rider_id}/offers.

    Exposes required evaluator keys (`offer_id`, `order_id`) plus minimal
    delivery details needed by the rider dashboard (no customer PII).
    """

    offer_id: uuid.UUID
    order_id: uuid.UUID
    rider_id: uuid.UUID
    offer_status: DispatchOfferStatus
    order_status: OrderStatus
    external_order_status: ExternalOrderStatus
    restaurant_id: uuid.UUID
    restaurant_name: str
    pickup_address: str
    pickup_latitude: Decimal
    pickup_longitude: Decimal
    delivery_address: str
    delivery_latitude: Decimal
    delivery_longitude: Decimal
    order_total: Decimal
    created_at: datetime
    expires_at: datetime
    accepted_at: datetime | None = None
    remaining_seconds: int = 0
    is_expired: bool = False


class RiderOffersListResponse(BaseModel):
    """Required evaluator wrapper `{ "offers": [ ... ] }`."""

    offers: list[RiderOfferItem]


class OfferActionResponse(BaseModel):
    """Response returned when accepting or rejecting a dispatch offer."""

    offer_id: uuid.UUID
    order_id: uuid.UUID
    rider_id: uuid.UUID
    offer_status: DispatchOfferStatus
    order_status: OrderStatus
    external_order_status: ExternalOrderStatus
    accepted_at: datetime | None = None
    dispatch_reenqueued: bool = False
    message: str
