"""Pydantic v2 schemas for RiderProfile and RiderLocation entities."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import RiderAvailability, VehicleType


class RiderProfileCreate(BaseModel):
    user_id: uuid.UUID
    vehicle_type: VehicleType
    max_order_capacity: int = Field(default=1, ge=1)


class RiderProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    vehicle_type: VehicleType
    availability_status: RiderAvailability
    max_order_capacity: int
    current_active_order_count: int
    created_at: datetime
    updated_at: datetime


class RiderLocationCreate(BaseModel):
    rider_id: uuid.UUID
    latitude: Decimal = Field(..., ge=Decimal("-90"), le=Decimal("90"))
    longitude: Decimal = Field(..., ge=Decimal("-180"), le=Decimal("180"))


class RiderLocationResponse(RiderLocationCreate):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    recorded_at: datetime
