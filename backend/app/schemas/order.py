"""Pydantic v2 schemas for Order, OrderItem, and OrderStatusHistory entities."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import OrderStatus


class OrderItemCreate(BaseModel):
    menu_item_id: uuid.UUID
    quantity: int = Field(..., gt=0)


class OrderItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    menu_item_id: uuid.UUID
    quantity: int
    unit_price: Decimal
    item_subtotal: Decimal


class OrderCreate(BaseModel):
    customer_user_id: uuid.UUID
    restaurant_id: uuid.UUID
    delivery_address: str = Field(..., min_length=4)
    delivery_latitude: Decimal = Field(..., ge=Decimal("-90"), le=Decimal("90"))
    delivery_longitude: Decimal = Field(..., ge=Decimal("-180"), le=Decimal("180"))
    idempotency_key: str = Field(..., min_length=1, max_length=128)
    items: list[OrderItemCreate] = Field(..., min_length=1)


class OrderStatusHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    previous_status: OrderStatus | None
    new_status: OrderStatus
    changed_by_user_id: uuid.UUID | None
    created_at: datetime


class OrderResponse(BaseModel):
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
