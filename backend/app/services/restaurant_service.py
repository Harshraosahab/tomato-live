"""Read-only restaurant and menu query service."""

import math
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.models.enums import RestaurantOperatingStatus
from app.models.restaurant import MenuItem, Restaurant
from app.schemas.restaurant import (
    MenuItemResponse,
    PaginatedRestaurantsResponse,
    RestaurantMenuResponse,
    RestaurantResponse,
)


def list_open_restaurants(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    search: str | None = None,
) -> PaginatedRestaurantsResponse:
    """Return paginated list of restaurants currently open for ordering."""
    conditions = [Restaurant.operating_status == RestaurantOperatingStatus.OPEN]
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        conditions.append(Restaurant.name.ilike(pattern))

    total = db.scalar(select(func.count(Restaurant.id)).where(*conditions)) or 0
    rows = db.scalars(
        select(Restaurant)
        .where(*conditions)
        .order_by(Restaurant.name.asc(), Restaurant.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PaginatedRestaurantsResponse(
        items=[RestaurantResponse.model_validate(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, math.ceil(total / page_size)) if total > 0 else 0,
    )


def get_open_restaurant_menu(
    db: Session,
    restaurant_id: uuid.UUID,
) -> RestaurantMenuResponse:
    """Return an open restaurant and its currently available menu items."""
    restaurant = db.scalar(
        select(Restaurant).where(
            Restaurant.id == restaurant_id,
            Restaurant.operating_status == RestaurantOperatingStatus.OPEN,
        )
    )
    if restaurant is None:
        raise NotFoundError("Restaurant not found or currently unavailable for ordering.")

    menu_items = db.scalars(
        select(MenuItem)
        .where(
            MenuItem.restaurant_id == restaurant.id,
            MenuItem.is_available.is_(True),
        )
        .order_by(MenuItem.name.asc())
    ).all()

    return RestaurantMenuResponse(
        restaurant=RestaurantResponse.model_validate(restaurant),
        items=[MenuItemResponse.model_validate(item) for item in menu_items],
    )
