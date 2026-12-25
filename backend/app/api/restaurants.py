"""Public restaurant discovery and menu read endpoints under /api/restaurants."""

import uuid

from fastapi import APIRouter, Query, status

from app.api.dependencies import DbSessionDep
from app.schemas.common import ErrorResponse
from app.schemas.restaurant import PaginatedRestaurantsResponse, RestaurantMenuResponse
from app.services.restaurant_service import (
    get_open_restaurant_menu,
    list_open_restaurants,
)

router = APIRouter(prefix="/api/restaurants", tags=["Restaurants & Menus"])


@router.get(
    "",
    response_model=PaginatedRestaurantsResponse,
    status_code=status.HTTP_200_OK,
    summary="List restaurants open for ordering",
    description="Returns paginated restaurants whose operating_status is `open`.",
)
def get_restaurants(
    db: DbSessionDep,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    q: str | None = Query(default=None, max_length=120, description="Optional name filter"),
) -> PaginatedRestaurantsResponse:
    """Return open restaurants available for ordering."""
    return list_open_restaurants(db, page=page, page_size=page_size, search=q)


@router.get(
    "/{restaurant_id}/menu",
    response_model=RestaurantMenuResponse,
    status_code=status.HTTP_200_OK,
    summary="Get available menu items for an open restaurant",
    responses={
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": "Restaurant not found or not open for ordering.",
        },
    },
)
def get_restaurant_menu(
    restaurant_id: uuid.UUID,
    db: DbSessionDep,
) -> RestaurantMenuResponse:
    """Return an open restaurant and its available menu items."""
    return get_open_restaurant_menu(db, restaurant_id)
