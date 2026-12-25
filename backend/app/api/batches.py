"""Smart order batching API endpoints (Part 11)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import select

from app.api.auth_dependencies import CurrentUserDep, require_roles
from app.api.dependencies import DbSessionDep, RedisDep, SettingsDep
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.models.batch import DispatchBatch, DispatchBatchOrder
from app.models.enums import OrderStatus, UserRole
from app.models.rider import RiderProfile
from app.models.user import User
from app.schemas.batch import CustomerBatchSummaryResponse, DispatchBatchResponse
from app.schemas.common import ErrorResponse
from app.services.batch_service import (
    get_batch_detail,
    list_batches_for_rider,
    start_batch_for_rider,
)
from app.services.order_service import transition_order_status

router = APIRouter(tags=["Smart Order Batching"])


def _get_rider_profile(db: DbSessionDep, user: User) -> RiderProfile:
    profile = db.scalar(select(RiderProfile).where(RiderProfile.user_id == user.id))
    if profile is None:
        raise ForbiddenError("Rider profile not found.")
    return profile


@router.get(
    "/api/riders/me/batches",
    response_model=list[DispatchBatchResponse],
    status_code=status.HTTP_200_OK,
    summary="List delivery batches assigned to the authenticated rider",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
    },
)
def get_my_batches(
    db: DbSessionDep,
    rider_user: Annotated[User, Depends(require_roles(UserRole.RIDER))],
) -> list[DispatchBatchResponse]:
    profile = _get_rider_profile(db, rider_user)
    return list_batches_for_rider(db, rider_profile=profile)


@router.get(
    "/api/riders/me/batches/{batch_id}",
    response_model=DispatchBatchResponse,
    status_code=status.HTTP_200_OK,
    summary="Get a specific delivery batch assigned to the authenticated rider",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
def get_my_batch_detail(
    batch_id: uuid.UUID,
    db: DbSessionDep,
    rider_user: Annotated[User, Depends(require_roles(UserRole.RIDER))],
) -> DispatchBatchResponse:
    return get_batch_detail(db, batch_id=batch_id, actor=rider_user)  # type: ignore[return-value]


@router.get(
    "/api/batches/{batch_id}",
    response_model=DispatchBatchResponse | CustomerBatchSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Get role-scoped batch details (rider, customer privacy-safe summary, restaurant, or admin)",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
def get_batch_by_id(
    batch_id: uuid.UUID,
    db: DbSessionDep,
    current_user: CurrentUserDep,
) -> DispatchBatchResponse | CustomerBatchSummaryResponse:
    return get_batch_detail(db, batch_id=batch_id, actor=current_user)


@router.post(
    "/api/riders/me/batches/{batch_id}/start",
    response_model=DispatchBatchResponse,
    status_code=status.HTTP_200_OK,
    summary="Start pickup for an assigned delivery batch",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
    },
)
def start_my_batch(
    batch_id: uuid.UUID,
    db: DbSessionDep,
    rider_user: Annotated[User, Depends(require_roles(UserRole.RIDER))],
) -> DispatchBatchResponse:
    profile = _get_rider_profile(db, rider_user)
    return start_batch_for_rider(
        db,
        batch_id=batch_id,
        rider_profile=profile,
        actor=rider_user,
    )


def _assert_order_in_rider_batch(
    db: DbSessionDep,
    *,
    batch_id: uuid.UUID,
    order_id: uuid.UUID,
    rider_profile: RiderProfile,
) -> None:
    batch = db.get(DispatchBatch, batch_id)
    if batch is None:
        raise NotFoundError("Batch not found.")
    if batch.rider_id != rider_profile.id:
        raise ForbiddenError("You can only update orders in your own batch.")
    member = db.scalar(
        select(DispatchBatchOrder).where(
            DispatchBatchOrder.batch_id == batch_id,
            DispatchBatchOrder.order_id == order_id,
        )
    )
    if member is None:
        raise NotFoundError("Order does not belong to this batch.")


@router.post(
    "/api/riders/me/batches/{batch_id}/orders/{order_id}/picked-up",
    response_model=DispatchBatchResponse,
    status_code=status.HTTP_200_OK,
    summary="Mark a batched order as picked up",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
    },
)
def mark_batch_order_picked_up(
    batch_id: uuid.UUID,
    order_id: uuid.UUID,
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    rider_user: Annotated[User, Depends(require_roles(UserRole.RIDER))],
) -> DispatchBatchResponse:
    profile = _get_rider_profile(db, rider_user)
    _assert_order_in_rider_batch(db, batch_id=batch_id, order_id=order_id, rider_profile=profile)
    transition_order_status(
        db=db,
        order_id=order_id,
        target_status=OrderStatus.PICKED_UP,
        actor=rider_user,
        redis=redis,
        settings=settings,
    )
    return get_batch_detail(db, batch_id=batch_id, actor=rider_user)  # type: ignore[return-value]


@router.post(
    "/api/riders/me/batches/{batch_id}/orders/{order_id}/delivered",
    response_model=DispatchBatchResponse,
    status_code=status.HTTP_200_OK,
    summary="Mark a batched order as delivered (releases rider capacity atomically)",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
    },
)
def mark_batch_order_delivered(
    batch_id: uuid.UUID,
    order_id: uuid.UUID,
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    rider_user: Annotated[User, Depends(require_roles(UserRole.RIDER))],
) -> DispatchBatchResponse:
    profile = _get_rider_profile(db, rider_user)
    _assert_order_in_rider_batch(db, batch_id=batch_id, order_id=order_id, rider_profile=profile)
    transition_order_status(
        db=db,
        order_id=order_id,
        target_status=OrderStatus.DELIVERED,
        actor=rider_user,
        redis=redis,
        settings=settings,
    )
    return get_batch_detail(db, batch_id=batch_id, actor=rider_user)  # type: ignore[return-value]
