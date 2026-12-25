"""Pydantic v2 schemas for RiderProfile, GPS location updates, and presence."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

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
    """Part 2 internal schema retained for compatibility with existing tests."""

    rider_id: uuid.UUID
    latitude: Decimal = Field(..., ge=Decimal("-90"), le=Decimal("90"))
    longitude: Decimal = Field(..., ge=Decimal("-180"), le=Decimal("180"))


class RiderLocationResponse(RiderLocationCreate):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    recorded_at: datetime


class RiderLocationUpdateRequest(BaseModel):
    """Payload for POST /api/riders/{rider_id}/location (exact evaluator format)."""

    lat: float = Field(..., ge=-90.0, le=90.0, description="Latitude in degrees (-90 to 90).")
    lng: float = Field(..., ge=-180.0, le=180.0, description="Longitude in degrees (-180 to 180).")
    accuracy: float | None = Field(default=None, ge=0.0, description="Optional GPS accuracy in meters.")
    heading: float | None = Field(default=None, ge=0.0, le=360.0, description="Optional heading in degrees (0 to 360).")
    speed: float | None = Field(default=None, ge=0.0, description="Optional speed in m/s.")


class RiderLocationUpdateResponse(BaseModel):
    """Response returned after persisting a valid rider GPS update."""

    rider_id: uuid.UUID
    user_id: uuid.UUID
    lat: float
    lng: float
    accuracy: float | None = None
    heading: float | None = None
    speed: float | None = None
    recorded_at: datetime
    last_seen_at: datetime
    availability_status: RiderAvailability
    presence_status: Literal["online", "offline"]
    location_fresh: bool
    is_online: bool
    stale_after_seconds: int


class RiderAvailabilityUpdateRequest(BaseModel):
    """Allow a rider to mark themselves explicitly available or offline."""

    availability_status: Literal["available", "offline"]


class RiderMeResponse(BaseModel):
    """Current rider profile combined with Redis presence metadata."""

    profile: RiderProfileResponse
    presence_status: Literal["online", "offline"]
    location_fresh: bool
    is_online: bool
    last_seen_at: datetime | None = None
    latest_location: dict[str, float | str | None] | None = None
    stale_after_seconds: int


class NearbyRiderResult(BaseModel):
    """Structured result returned by Redis GEO radius lookups."""

    rider_id: str
    lat: float
    lng: float
    distance_km: float
    last_seen_at: datetime | None = None
    age_seconds: float | None = None
    is_stale: bool = False
