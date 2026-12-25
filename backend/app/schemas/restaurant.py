"""Pydantic v2 schemas for Restaurant and MenuItem entities."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import RestaurantOperatingStatus


class RestaurantBase(BaseModel):
    name: str = Field(..., min_length=2, max_length=180)
    description: str | None = None
    address: str = Field(..., min_length=4)
    latitude: Decimal = Field(..., ge=Decimal("-90"), le=Decimal("90"))
    longitude: Decimal = Field(..., ge=Decimal("-180"), le=Decimal("180"))


class RestaurantCreate(RestaurantBase):
    owner_user_id: uuid.UUID
    operating_status: RestaurantOperatingStatus = RestaurantOperatingStatus.CLOSED


class RestaurantResponse(RestaurantBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_user_id: uuid.UUID
    operating_status: RestaurantOperatingStatus
    created_at: datetime
    updated_at: datetime


class PaginatedRestaurantsResponse(BaseModel):
    items: list[RestaurantResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class MenuItemBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    description: str | None = None
    price: Decimal = Field(..., gt=Decimal("0"))
    is_available: bool = True


class MenuItemCreate(MenuItemBase):
    restaurant_id: uuid.UUID


class MenuItemResponse(MenuItemBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    restaurant_id: uuid.UUID
    created_at: datetime
    updated_at: datetime


class RestaurantMenuResponse(BaseModel):
    restaurant: RestaurantResponse
    items: list[MenuItemResponse]
