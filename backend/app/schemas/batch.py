"""Pydantic v2 schemas for Part 11 smart order batching."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from app.models.enums import BatchStatus, ExternalOrderStatus, OrderStatus


class BatchOrderSummary(BaseModel):
    """Order entry inside a batch (scoped strictly by caller authorization)."""

    order_id: uuid.UUID
    restaurant_id: uuid.UUID | None = None
    restaurant_name: str | None = None
    pickup_address: str | None = None
    delivery_address: str | None = None
    order_status: OrderStatus
    external_status: ExternalOrderStatus
    stop_sequence: int
    pickup_sequence: int
    delivery_sequence: int
    is_active: bool
    assigned_at: datetime
    picked_up_at: datetime | None = None
    delivered_at: datetime | None = None
    cancelled_at: datetime | None = None
    completed_at: datetime | None = None


class BatchStopItem(BaseModel):
    """Ordered pickup or delivery stop in the rider's approximate route."""

    sequence: int
    stop_type: str  # "pickup" | "delivery"
    order_id: uuid.UUID
    label: str
    address: str | None = None
    latitude: Decimal | None = None
    longitude: Decimal | None = None
    completed: bool = False


class DispatchBatchResponse(BaseModel):
    """Detailed batch view for the assigned rider, restaurant (scoped), or admin."""

    id: uuid.UUID
    rider_id: uuid.UUID
    batch_status: BatchStatus
    max_capacity: int
    current_order_count: int
    total_route_distance_km: float
    estimated_completion_minutes: int | None = None
    estimated_completion_at: datetime | None = None
    is_approximate_route: bool = True
    route_note: str = (
        "Approximate straight-line Haversine route estimate (no live traffic or road navigation)."
    )
    orders: list[BatchOrderSummary] = Field(default_factory=list)
    stops: list[BatchStopItem] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None


class CustomerBatchSummaryResponse(BaseModel):
    """Privacy-safe batch summary for a customer (zero other customer PII/addresses/order IDs)."""

    batch_id: uuid.UUID
    batch_status: BatchStatus
    order_id: uuid.UUID
    current_stop_sequence: int
    pickup_sequence: int
    delivery_sequence: int
    delivery_sequence_position: int
    active_order_count: int
    estimated_completion_minutes: int | None = None
    estimated_completion_at: datetime | None = None
    is_approximate: bool = True
    note: str = (
        "Part of a multi-order route. Approximate straight-line estimate (no live traffic or road routing)."
    )
