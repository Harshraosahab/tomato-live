"""Pydantic v2 schemas for Order, OrderItem, and OrderStatusHistory entities."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import ExternalOrderStatus, OrderStatus, PaymentStatus
from app.services.order_state_machine import to_external_status


class OrderItemCreate(BaseModel):
    """Single item requested during order creation.

    Any client-supplied pricing fields (e.g., price, subtotal) are ignored;
    database menu prices are always authoritative.
    """

    menu_item_id: uuid.UUID
    quantity: int = Field(..., gt=0, le=100)


class OrderItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    menu_item_id: uuid.UUID
    menu_item_name: str | None = None
    quantity: int
    unit_price: Decimal
    item_subtotal: Decimal


class OrderCreateRequest(BaseModel):
    """Public request schema for POST /api/orders (CUSTOMER only)."""

    restaurant_id: uuid.UUID
    items: list[OrderItemCreate] = Field(..., min_length=1, max_length=100)
    delivery_address: str = Field(..., min_length=4, max_length=500)
    delivery_latitude: Decimal = Field(..., ge=Decimal("-90"), le=Decimal("90"))
    delivery_longitude: Decimal = Field(..., ge=Decimal("-180"), le=Decimal("180"))

    @field_validator("delivery_address")
    @classmethod
    def strip_address(cls, value: str) -> str:
        trimmed = value.strip()
        if len(trimmed) < 4:
            raise ValueError("Delivery address must be at least 4 characters.")
        return trimmed


class OrderCreate(BaseModel):
    """Part 2 internal schema retained for compatibility with existing tests."""

    customer_user_id: uuid.UUID
    restaurant_id: uuid.UUID
    delivery_address: str = Field(..., min_length=4)
    delivery_latitude: Decimal = Field(..., ge=Decimal("-90"), le=Decimal("90"))
    delivery_longitude: Decimal = Field(..., ge=Decimal("-180"), le=Decimal("180"))
    idempotency_key: str = Field(..., min_length=1, max_length=128)
    items: list[OrderItemCreate] = Field(..., min_length=1)


class OrderStatusUpdateRequest(BaseModel):
    """Request schema for POST /api/orders/{order_id}/status."""

    status: OrderStatus

    @field_validator("status", mode="before")
    @classmethod
    def normalize_status(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value


class OrderStatusHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    previous_status: OrderStatus | None
    new_status: OrderStatus
    changed_by_user_id: uuid.UUID | None
    created_at: datetime


class OrderResponse(BaseModel):
    """ORM-compatible base response retained for Part 2 tests."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    customer_user_id: uuid.UUID
    restaurant_id: uuid.UUID
    assigned_rider_id: uuid.UUID | None
    order_status: OrderStatus
    subtotal: Decimal
    delivery_fee: Decimal
    total: Decimal
    delivery_address: str
    delivery_latitude: Decimal
    delivery_longitude: Decimal
    idempotency_key: str
    created_at: datetime
    updated_at: datetime


class OrderDetailResponse(BaseModel):
    """Full order payload returned by order API endpoints.

    Exposes internal `status` / `order_status` alongside the official external
    challenge status `external_status` (`PLACED`, `ACCEPTED`, `READY`,
    `PICKED_UP`, `DELIVERED`, `CANCELLED`).
    """

    id: uuid.UUID
    status: OrderStatus
    order_status: OrderStatus
    external_status: ExternalOrderStatus | None = None
    payment_status: PaymentStatus = PaymentStatus.PENDING
    customer_user_id: uuid.UUID
    restaurant_id: uuid.UUID
    restaurant_name: str
    assigned_rider_id: uuid.UUID | None = None
    subtotal: Decimal
    delivery_fee: Decimal
    total: Decimal
    delivery_address: str
    delivery_latitude: Decimal
    delivery_longitude: Decimal
    items: list[OrderItemResponse]
    status_history: list[OrderStatusHistoryResponse] = Field(default_factory=list)
    allowed_next_statuses: list[OrderStatus] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _populate_external_status(self) -> "OrderDetailResponse":
        if self.external_status is None:
            self.external_status = to_external_status(self.order_status)
        return self


class PaginatedOrdersResponse(BaseModel):
    """Paginated listing of orders."""

    items: list[OrderDetailResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
