"""Reusable JWT authentication and role-based authorization dependencies."""

import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config.settings import Settings, get_settings
from app.core.constants import READ_ONLY_DEMO_ADMIN_EMAIL
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.security import decode_access_token
from app.database.session import get_db
from app.models.enums import AccountStatus, UserRole
from app.models.user import User

# auto_error=False allows returning our standard JSON error envelope on missing tokens.
bearer_scheme = HTTPBearer(
    scheme_name="JWTBearer",
    description="Paste your JWT access token returned by POST /api/auth/login or /api/auth/register.",
    auto_error=False,
)


_SAFE_HTTP_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def is_read_only_demo_admin(user: User) -> bool:
    """Return True when the authenticated user is the dedicated read-only demo admin."""
    return (
        user.role == UserRole.ADMIN
        and user.email.strip().lower() == READ_ONLY_DEMO_ADMIN_EMAIL
    )


def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> User:
    """Validate Bearer JWT and load the authoritative user record from the database."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Authentication credentials were not provided.")

    payload = decode_access_token(credentials.credentials, settings)
    try:
        user_id = uuid.UUID(payload["sub"])
    except (ValueError, TypeError) as exc:
        raise UnauthorizedError("Invalid access token subject.") from exc

    user = db.get(User, user_id)
    if user is None:
        raise UnauthorizedError("User account not found.")

    if user.account_status != AccountStatus.ACTIVE:
        raise UnauthorizedError("This account is inactive or suspended.")

    if is_read_only_demo_admin(user) and request.method.upper() not in _SAFE_HTTP_METHODS:
        raise ForbiddenError("Demo admin account is read-only and cannot perform this action.")

    return user


def require_roles(*allowed_roles: UserRole) -> Callable[[User], User]:
    """Build a FastAPI dependency restricting access to the specified roles."""
    allowed = frozenset(allowed_roles)

    def _role_checker(
        current_user: Annotated[User, Depends(get_current_user)],
    ) -> User:
        if current_user.role not in allowed:
            raise ForbiddenError("You do not have permission to access this resource.")
        return current_user

    return _role_checker


# Reusable role dependency aliases for future routers
CurrentUserDep = Annotated[User, Depends(get_current_user)]
require_customer = require_roles(UserRole.CUSTOMER)
require_restaurant = require_roles(UserRole.RESTAURANT)
require_rider = require_roles(UserRole.RIDER)
require_admin = require_roles(UserRole.ADMIN)
