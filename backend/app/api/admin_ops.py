"""Admin-only platform operations overview endpoint (real PostgreSQL counts, zero PII/secrets)."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select

from app.api.auth_dependencies import require_roles
from app.api.dependencies import DbSessionDep, SettingsDep
from app.models.batch import DispatchBatch
from app.models.dispatch import DispatchOffer
from app.models.enums import (
    BatchStatus,
    DispatchOfferStatus,
    OrderStatus,
    PaymentStatus,
    RestaurantOperatingStatus,
    RiderAvailability,
    UserRole,
)
from app.models.order import Order
from app.models.payment import Payment
from app.models.restaurant import Restaurant
from app.models.rider import RiderProfile
from app.models.user import User
from app.schemas.common import ErrorResponse

router = APIRouter(prefix="/api/admin", tags=["Admin Operations"])


@router.get(
    "/overview",
    status_code=status.HTTP_200_OK,
    summary="Get real platform operational summary counts (ADMIN only, zero PII/secrets)",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
    },
)
def get_admin_overview(
    db: DbSessionDep,
    settings: SettingsDep,
    _admin: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
) -> dict:
    user_role_rows = db.execute(select(User.role, func.count(User.id)).group_by(User.role)).all()
    users_by_role = {r.value: 0 for r in UserRole}
    for role, cnt in user_role_rows:
        users_by_role[role.value] = int(cnt)

    total_restaurants = db.scalar(select(func.count(Restaurant.id))) or 0
    open_restaurants = (
        db.scalar(
            select(func.count(Restaurant.id)).where(
                Restaurant.operating_status == RestaurantOperatingStatus.OPEN
            )
        )
        or 0
    )

    order_rows = db.execute(
        select(Order.order_status, func.count(Order.id)).group_by(Order.order_status)
    ).all()
    orders_by_status = {s.value: 0 for s in OrderStatus}
    for st, cnt in order_rows:
        orders_by_status[st.value] = int(cnt)

    payment_rows = db.execute(
        select(Payment.payment_status, func.count(Payment.id)).group_by(Payment.payment_status)
    ).all()
    payments_by_status = {s.value: 0 for s in PaymentStatus}
    for st, cnt in payment_rows:
        payments_by_status[st.value] = int(cnt)

    rider_rows = db.execute(
        select(RiderProfile.availability_status, func.count(RiderProfile.id)).group_by(
            RiderProfile.availability_status
        )
    ).all()
    riders_by_availability = {s.value: 0 for s in RiderAvailability}
    for st, cnt in rider_rows:
        riders_by_availability[st.value] = int(cnt)

    pending_offers = (
        db.scalar(
            select(func.count(DispatchOffer.id)).where(
                DispatchOffer.offer_status == DispatchOfferStatus.PENDING
            )
        )
        or 0
    )
    active_batches = (
        db.scalar(
            select(func.count(DispatchBatch.id)).where(
                DispatchBatch.batch_status.notin_((BatchStatus.COMPLETED, BatchStatus.CANCELLED))
            )
        )
        or 0
    )

    return {
        "users": {
            "total": sum(users_by_role.values()),
            "by_role": users_by_role,
        },
        "restaurants": {
            "total": int(total_restaurants),
            "open": int(open_restaurants),
        },
        "orders": {
            "total": sum(orders_by_status.values()),
            "by_status": orders_by_status,
        },
        "payments": {
            "total": sum(payments_by_status.values()),
            "by_status": payments_by_status,
        },
        "riders": {
            "total": sum(riders_by_availability.values()),
            "by_availability": riders_by_availability,
        },
        "dispatch": {
            "pending_offers": int(pending_offers),
            "active_batches": int(active_batches),
        },
        "features": {
            "batching_enabled": bool(settings.batching_enabled),
            "surge_dispatch_enabled": bool(settings.surge_dispatch_enabled),
            "sla_priority_enabled": bool(settings.sla_priority_enabled),
            "rate_limit_enabled": bool(settings.rate_limit_enabled),
            "rate_limit_redis_fail_open": bool(settings.rate_limit_redis_fail_open),
            "eval_actors_enabled": bool(settings.eval_actors_enabled),
        },
    }
