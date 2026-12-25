"""Part 12 surge-aware dispatch API endpoints (priority only; never alters pricing)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select

from app.api.auth_dependencies import require_roles
from app.api.dependencies import DbSessionDep, RedisDep, SettingsDep
from app.core.exceptions import ForbiddenError, NotFoundError
from app.models.enums import UserRole
from app.models.rider import RiderProfile
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.surge import (
    RiderDispatchPriorityResponse,
    SurgeMetricsSummaryResponse,
    SurgeZoneMetricsResponse,
)
from app.services.surge_service import (
    build_surge_metrics_summary,
    compute_surge_zones,
    get_rider_dispatch_priority,
)

router = APIRouter(tags=["Surge-Aware Dispatch"])


@router.get(
    "/api/admin/dispatch/surge-zones",
    response_model=list[SurgeZoneMetricsResponse],
    status_code=status.HTTP_200_OK,
    summary="List geographic surge zones and demand/supply metrics (ADMIN only)",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
    },
)
def list_surge_zones(
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    _admin: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
    refresh: bool = Query(default=False, description="Bypass Redis cache and recalculate live."),
) -> list[SurgeZoneMetricsResponse]:
    zones, _ = compute_surge_zones(db, redis, settings=settings, use_cache=not refresh)
    return zones


@router.get(
    "/api/admin/dispatch/surge-zones/{zone_id}",
    response_model=SurgeZoneMetricsResponse,
    status_code=status.HTTP_200_OK,
    summary="Get metrics for a specific surge zone (ADMIN only)",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
def get_surge_zone_detail(
    zone_id: str,
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    _admin: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
    refresh: bool = Query(default=False),
) -> SurgeZoneMetricsResponse:
    zones, _ = compute_surge_zones(db, redis, settings=settings, use_cache=not refresh)
    match = next((z for z in zones if z.zone_id == zone_id), None)
    if match is None:
        raise NotFoundError("Surge zone not found.")
    return match


@router.get(
    "/api/admin/dispatch/surge-metrics",
    response_model=SurgeMetricsSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Get system-wide surge-aware dispatch summary metrics (ADMIN only)",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
    },
)
def get_surge_metrics_summary(
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    _admin: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
    refresh: bool = Query(default=False),
) -> SurgeMetricsSummaryResponse:
    return build_surge_metrics_summary(db, redis, settings=settings, use_cache=not refresh)


@router.get(
    "/api/riders/me/dispatch-priority",
    response_model=RiderDispatchPriorityResponse,
    status_code=status.HTTP_200_OK,
    summary="Get privacy-safe dispatch priority info for the rider's current zone (RIDER only)",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
    },
)
def get_my_dispatch_priority(
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    rider_user: Annotated[User, Depends(require_roles(UserRole.RIDER))],
) -> RiderDispatchPriorityResponse:
    profile = db.scalar(select(RiderProfile).where(RiderProfile.user_id == rider_user.id))
    if profile is None:
        raise ForbiddenError("Rider profile not found.")
    return get_rider_dispatch_priority(db, redis, rider_profile=profile, settings=settings)
