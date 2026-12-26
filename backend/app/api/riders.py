"""Rider location management and presence endpoints under /api/riders."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.auth_dependencies import require_rider, require_roles
from app.api.dependencies import DbSessionDep, RedisDep, SettingsDep
from app.models.enums import RiderAvailability, UserRole
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.dispatch import OfferActionResponse, RiderOffersListResponse
from app.schemas.rider import (
    RiderAvailabilityUpdateRequest,
    RiderLocationUpdateRequest,
    RiderLocationUpdateResponse,
    RiderMeResponse,
    RiderProfileResponse,
)
from app.services.dispatch_service import (
    accept_rider_offer,
    list_offers_for_rider,
    reject_rider_offer,
)
from app.services.rider_location_service import (
    get_rider_me_status,
    record_rider_location,
    resolve_authorized_rider_profile,
    update_rider_availability,
)

router = APIRouter(prefix="/api/riders", tags=["Riders & Location"])


@router.get(
    "/me",
    response_model=RiderMeResponse,
    status_code=status.HTTP_200_OK,
    summary="Get authenticated rider profile and Redis presence",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
def get_my_rider_status(
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    rider_user: Annotated[User, Depends(require_rider)],
) -> RiderMeResponse:
    """Return the signed-in rider's profile, availability, and latest Redis location."""
    return get_rider_me_status(db, redis, rider_user=rider_user, settings=settings)


@router.patch(
    "/me/availability",
    response_model=RiderProfileResponse,
    status_code=status.HTTP_200_OK,
    summary="Toggle authenticated rider availability (available / offline)",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
    },
)
def patch_my_availability(
    payload: RiderAvailabilityUpdateRequest,
    db: DbSessionDep,
    rider_user: Annotated[User, Depends(require_rider)],
) -> RiderProfileResponse:
    """Explicitly set rider availability without coupling it to GPS pings."""
    target = RiderAvailability(payload.availability_status)
    return update_rider_availability(db, rider_user=rider_user, new_status=target)


@router.post(
    "/{rider_id}/location",
    response_model=RiderLocationUpdateResponse,
    status_code=status.HTTP_200_OK,
    summary="Update rider GPS location in Redis GEO and PostgreSQL",
    description=(
        "Stores the rider's latest GPS position in Redis GEO (`riders:geo`), refreshes "
        "`riders:last_seen`, and records a `RiderLocation` history entry in PostgreSQL. "
        "Accepts either `RiderProfile.id` or `RiderProfile.user_id`. "
        "Riders may update only their own location; admins may update any rider."
    ),
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse},
    },
)
def submit_rider_location(
    rider_id: uuid.UUID,
    payload: RiderLocationUpdateRequest,
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    actor: Annotated[User, Depends(require_roles(UserRole.RIDER, UserRole.ADMIN))],
) -> RiderLocationUpdateResponse:
    """Validate ownership and persist a rider's GPS update."""
    profile = resolve_authorized_rider_profile(
        db,
        rider_id_param=rider_id,
        actor=actor,
    )
    target_user = actor if profile.user_id == actor.id else db.get(User, profile.user_id)
    assert target_user is not None
    return record_rider_location(
        db,
        redis,
        rider_profile=profile,
        target_user=target_user,
        payload=payload,
        settings=settings,
    )


@router.get(
    "/{rider_id}/offers",
    response_model=RiderOffersListResponse,
    status_code=status.HTTP_200_OK,
    summary="List delivery offers for a rider",
    description=(
        "Returns `{ \"offers\": [{ \"offer_id\", \"order_id\", ... }] }` strictly scoped "
        "to the targeted rider profile. Accepts either `RiderProfile.id` or `RiderProfile.user_id`. "
        "Riders may inspect only their own offers; admins may inspect any rider."
    ),
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
def get_rider_offers(
    rider_id: uuid.UUID,
    db: DbSessionDep,
    actor: Annotated[User, Depends(require_roles(UserRole.RIDER, UserRole.ADMIN))],
) -> RiderOffersListResponse:
    """List pending and recent dispatch offers belonging to the authorized rider."""
    profile = resolve_authorized_rider_profile(
        db,
        rider_id_param=rider_id,
        actor=actor,
    )
    return list_offers_for_rider(db, rider_profile=profile)


@router.post(
    "/{rider_id}/offers/{offer_id}/accept",
    response_model=OfferActionResponse,
    status_code=status.HTTP_200_OK,
    summary="Accept a pending delivery offer",
    description=(
        "Allows the targeted rider to accept an unexpired pending offer. "
        "Updates offer, order (`assigned`), rider (`busy`, active count +1), and "
        "`OrderStatusHistory` inside one database transaction with conditional state checks. "
        "Multi-worker race-condition locking is enforced inside PostgreSQL offer acceptance transactions."
    ),
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
    },
)
def accept_offer(
    rider_id: uuid.UUID,
    offer_id: uuid.UUID,
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    actor: Annotated[User, Depends(require_roles(UserRole.RIDER, UserRole.ADMIN))],
) -> OfferActionResponse:
    """Accept a pending dispatch offer owned by the authorized rider."""
    profile = resolve_authorized_rider_profile(
        db,
        rider_id_param=rider_id,
        actor=actor,
    )
    return accept_rider_offer(
        db,
        rider_profile=profile,
        offer_id=offer_id,
        redis=redis,
        settings=settings,
    )


@router.post(
    "/{rider_id}/offers/{offer_id}/reject",
    response_model=OfferActionResponse,
    status_code=status.HTTP_200_OK,
    summary="Reject a pending delivery offer",
    description=(
        "Marks a pending offer as `rejected` and records an `offer_rejected` row in "
        "`dispatch_outbox_events` inside the same PostgreSQL transaction so the background "
        "publisher delivers it reliably to Redis Streams for the next eligible rider."
    ),
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
    },
)
def reject_offer(
    rider_id: uuid.UUID,
    offer_id: uuid.UUID,
    db: DbSessionDep,
    redis: RedisDep,
    settings: SettingsDep,
    actor: Annotated[User, Depends(require_roles(UserRole.RIDER, UserRole.ADMIN))],
) -> OfferActionResponse:
    """Reject a pending dispatch offer and re-enqueue redispatch if order remains eligible."""
    profile = resolve_authorized_rider_profile(
        db,
        rider_id_param=rider_id,
        actor=actor,
    )
    return reject_rider_offer(
        db,
        redis,
        rider_profile=profile,
        offer_id=offer_id,
        settings=settings,
    )
