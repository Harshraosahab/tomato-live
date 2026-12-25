"""Password hashing (Argon2id) and JWT signing/verification utilities."""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.config.settings import Settings
from app.core.exceptions import UnauthorizedError
from app.models.enums import UserRole

ALLOWED_JWT_ALGORITHMS = frozenset({"HS256", "HS384", "HS512"})

_password_hasher = PasswordHasher()
# Precomputed dummy hash used to mitigate simple timing differences on unknown emails.
_DUMMY_PASSWORD_HASH = _password_hasher.hash("dummy_timing_protection_value")


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def verify_dummy_password(plain_password: str) -> None:
    """Run a constant-work dummy verification when an email is not found."""
    verify_password(plain_password, _DUMMY_PASSWORD_HASH)


def _ensure_safe_algorithm(algorithm: str) -> str:
    if algorithm not in ALLOWED_JWT_ALGORITHMS:
        raise ValueError("Unsupported JWT signing algorithm configured")
    return algorithm


def create_access_token(
    user_id: uuid.UUID,
    role: UserRole,
    settings: Settings,
    expires_delta: timedelta | None = None,
) -> tuple[str, int]:
    """Create a signed JWT access token and return (token, expires_in_seconds)."""
    algorithm = _ensure_safe_algorithm(settings.jwt_algorithm)
    now = datetime.now(timezone.utc)
    delta = expires_delta or timedelta(minutes=settings.access_token_expire_minutes)
    expire_at = now + delta

    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": role.value,
        "iat": int(now.timestamp()),
        "exp": int(expire_at.timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=algorithm)
    return token, max(0, int(delta.total_seconds()))


def decode_access_token(token: str, settings: Settings) -> dict[str, Any]:
    """Decode and validate a JWT access token without exposing token contents."""
    algorithm = _ensure_safe_algorithm(settings.jwt_algorithm)
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[algorithm],
            options={"require": ["sub", "exp", "iat"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Access token has expired.") from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedError("Invalid access token.") from exc

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise UnauthorizedError("Invalid access token subject.")
    return payload
