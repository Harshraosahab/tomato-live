"""Authentication API endpoints under /api/auth."""

from fastapi import APIRouter, status

from app.api.auth_dependencies import CurrentUserDep
from app.api.dependencies import DbSessionDep, SettingsDep
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse
from app.schemas.common import ErrorResponse
from app.schemas.user import UserResponse
from app.services.auth_service import authenticate_user, register_user

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
    description=(
        "Allows self-registration for `customer`, `restaurant`, and `rider` roles. "
        "Public registration for `admin` is rejected with HTTP 403. "
        "Email addresses are normalized to lowercase and passwords are hashed with Argon2id."
    ),
    responses={
        status.HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Public registration with the admin role is forbidden.",
        },
        status.HTTP_409_CONFLICT: {
            "model": ErrorResponse,
            "description": "An account with this email address already exists.",
        },
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ErrorResponse,
            "description": "Request validation failed.",
        },
    },
)
def register(
    payload: RegisterRequest,
    db: DbSessionDep,
    settings: SettingsDep,
) -> TokenResponse:
    """Create a new user account and return a JWT access token with safe user metadata."""
    return register_user(db=db, payload=payload, settings=settings)


@router.post(
    "/login",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate and obtain a JWT access token",
    description=(
        "Verifies email and password against the stored Argon2id hash. "
        "Returns HTTP 401 with a generic error message for unknown emails or wrong passwords."
    ),
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Invalid email or password.",
        },
        status.HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": "Account is inactive or suspended.",
        },
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": ErrorResponse,
            "description": "Request validation failed.",
        },
    },
)
def login(
    payload: LoginRequest,
    db: DbSessionDep,
    settings: SettingsDep,
) -> TokenResponse:
    """Authenticate an existing active account and return a signed JWT access token."""
    return authenticate_user(db=db, payload=payload, settings=settings)


@router.get(
    "/me",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get the authenticated user profile",
    description=(
        "Requires a valid JWT Bearer access token. Loads the current user record and role "
        "from the database. Never exposes `password_hash`."
    ),
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": "Missing, invalid, expired token, or inactive account.",
        },
    },
)
def me(current_user: CurrentUserDep) -> UserResponse:
    """Return the currently authenticated user's safe profile."""
    return UserResponse.model_validate(current_user)
