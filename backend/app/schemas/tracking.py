"""Pydantic v2 schemas for Part 9 real-time order tracking and ETA snapshots."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import ExternalOrderStatus, OrderStatus, VehicleType
from app.schemas.order import OrderStatusHistoryResponse


class TrackingRestaurantSummary(BaseModel):
    id: uuid.UUID
    name: str
    address: str
    latitude: Decimal
    longitude: Decimal


class TrackingDestinationSummary(BaseModel):
    address: str
    latitude: Decimal
    longitude: Decimal


class TrackingRiderSummary(BaseModel):
    """Non-PII rider summary (no email, phone, or password metadata)."""

    rider_id: uuid.UUID
    vehicle_type: VehicleType


class TrackingSnapshotResponse(BaseModel):
    """Authoritative order tracking snapshot returned by GET /api/orders/{order_id}/tracking and SSE."""

    order_id: uuid.UUID
    order_status: OrderStatus
    external_status: ExternalOrderStatus
    restaurant: TrackingRestaurantSummary
    destination: TrackingDestinationSummary
    assigned_rider: TrackingRiderSummary | None = None
    rider_location: dict[str, Any] | None = None
    location_available: bool = False
    eta: dict[str, Any] | None = None
    batch_info: dict[str, Any] | None = None
    status_history: list[OrderStatusHistoryResponse] = Field(default_factory=list)
    is_terminal: bool = False
    snapshot_at: datetime
    last_event_id: str | None = None
