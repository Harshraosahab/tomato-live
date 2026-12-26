"""Part 14 admin-only SLA-aware priority dispatch monitoring APIs."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.auth_dependencies import require_roles
from app.api.dependencies import DbSessionDep, RedisDep, SettingsDep
from app.core.exceptions import NotFoundError
from app.models.batch import DispatchBatchOrder
from app.models.enums import UserRole
from app.models.order import Order
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.sla import (
    PaginatedSlaOrdersResponse,
    SlaMetricsSummaryResponse,
    SlaOrderSummaryResponse,
)
from app.schemas.surge import SurgeLevel
from app.services.sla_service import (
    build_sla_metrics_summary,
    build_sla_order_summary,
    list_sla_orders_paginated,
)
from app.services.surge_service import compute_surge_zones, zone_key_for_coords

router = APIRouter(prefix="/api/admin/dispatch", tags=["SLA Priority Dispatch"])


@router.get(
    "/sla-metrics",
    response_model=SlaMetricsSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Get system-wide SLA risk summary metrics (ADMIN only, no customer PII)",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
    },
)
def get_sla_metrics(
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    _admin: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
) -> SlaMetricsSummaryResponse:
    return build_sla_metrics_summary(db, redis, settings=settings)


@router.get(
    "/sla-orders",
    response_model=PaginatedSlaOrdersResponse,
    status_code=status.HTTP_200_OK,
    summary="List active orders ordered by SLA-aware priority score (ADMIN only)",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
    },
)
def list_sla_orders(
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    _admin: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> PaginatedSlaOrdersResponse:
    return list_sla_orders_paginated(
        db, redis, settings=settings, page=page, page_size=page_size
    )


@router.get(
    "/sla-orders/{order_id}",
    response_model=SlaOrderSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Get SLA risk and priority details for one order (ADMIN only, no customer PII)",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
def get_sla_order_detail(
    order_id: uuid.UUID,
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    _admin: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
) -> SlaOrderSummaryResponse:
    order = db.scalar(
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.restaurant))
    )
    if order is None:
        raise NotFoundError("Order not found.")

    is_batched = (
        db.scalar(
            select(DispatchBatchOrder.id).where(
                DispatchBatchOrder.order_id == order.id,
                DispatchBatchOrder.is_active.is_(True),
            )
        )
        is not None
    )

    surge_level = SurgeLevel.NORMAL
    surge_mult = 1.0
    if settings.surge_dispatch_enabled and order.restaurant is not None:
        zones, _ = compute_surge_zones(db, redis, settings=settings)
        zid, _, _ = zone_key_for_coords(
            float(order.restaurant.latitude),
            float(order.restaurant.longitude),
            settings.surge_zone_radius_km,
        )
        z = next((item for item in zones if item.zone_id == zid), None)
        if z is not None:
            surge_level = z.surge_level
            surge_mult = z.priority_multiplier

    return build_sla_order_summary(
        order,
        is_batched=is_batched,
        surge_level=surge_level,
        surge_multiplier=surge_mult,
        settings=settings,
    )
