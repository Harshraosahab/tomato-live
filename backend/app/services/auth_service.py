"""Authentication service handling registration, password verification, and JWT issuance."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config.settings import Settings
from app.core.exceptions import ConflictError, ForbiddenError, UnauthorizedError
from app.core.logging import get_logger
from app.core.security import (
    create_access_token,
    hash_password,
    verify_dummy_password,
    verify_password,
)
from app.models.enums import AccountStatus, RiderAvailability, UserRole, VehicleType
from app.models.rider import RiderProfile
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse
from app.schemas.user import UserResponse

logger = get_logger(__name__)

PERMITTED_SELF_REGISTRATION_ROLES = frozenset(
    {UserRole.CUSTOMER, UserRole.RESTAURANT, UserRole.RIDER}
)


def register_user(
    db: Session,
    payload: RegisterRequest,
    settings: Settings,
) -> TokenResponse:
    """Register a new customer, restaurant, or rider account and return a JWT."""
    if payload.role not in PERMITTED_SELF_REGISTRATION_ROLES:
        raise ForbiddenError("Public registration is not permitted for the admin role.")

    existing = db.scalar(select(User).where(User.email == payload.email))
    if existing is not None:
        raise ConflictError("An account with this email address already exists.")

    user = User(
        full_name=payload.full_name,
        email=payload.email,
        phone_number=payload.phone_number,
        password_hash=hash_password(payload.password),
        role=payload.role,
        account_status=AccountStatus.ACTIVE,
    )
    db.add(user)

    try:
        db.flush()

        # Create the required RiderProfile when a rider registers.
        # Restaurant stores require real address/coordinates and are created later.
        if payload.role == UserRole.RIDER:
            rider_profile = RiderProfile(
                user_id=user.id,
                vehicle_type=payload.vehicle_type or VehicleType.SCOOTER,
                availability_status=RiderAvailability.OFFLINE,
                max_order_capacity=1,
                current_active_order_count=0,
            )
            db.add(rider_profile)

        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("An account with this email address already exists.") from exc

    db.refresh(user)
    token, expires_in = create_access_token(user.id, user.role, settings)

    logger.info("User registered", extra={"user_id": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        user=UserResponse.model_validate(user),
    )


def authenticate_user(
    db: Session,
    payload: LoginRequest,
    settings: Settings,
) -> TokenResponse:
    """Verify credentials and issue a signed JWT access token."""
    user = db.scalar(select(User).where(User.email == payload.email))
    if user is None:
        verify_dummy_password(payload.password)
        raise UnauthorizedError("Invalid email or password.")

    if not verify_password(payload.password, user.password_hash):
        raise UnauthorizedError("Invalid email or password.")

    if user.account_status != AccountStatus.ACTIVE:
        raise ForbiddenError("This account is inactive or suspended.")

    token, expires_in = create_access_token(user.id, user.role, settings)

    logger.info("User authenticated", extra={"user_id": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        user=UserResponse.model_validate(user),
    )
