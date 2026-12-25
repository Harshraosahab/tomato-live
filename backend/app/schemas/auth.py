"""Pydantic v2 schemas for authentication requests and responses."""

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.models.enums import UserRole, VehicleType
from app.schemas.user import UserResponse

_EMAIL_REGEX = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def normalize_email(value: str) -> str:
    """Trim whitespace, lowercase, and validate basic email structure."""
    normalized = value.strip().lower()
    if not _EMAIL_REGEX.match(normalized):
        raise ValueError("Invalid email address format")
    return normalized


class RegisterRequest(BaseModel):
    """Public self-registration payload (admin role is rejected by service)."""

    full_name: str = Field(..., min_length=2, max_length=150)
    email: str = Field(..., min_length=5, max_length=255)
    phone_number: str = Field(..., min_length=8, max_length=20)
    password: str = Field(..., min_length=8, max_length=128)
    role: UserRole = Field(
        ...,
        description="Permitted self-registration roles: customer, restaurant, rider. Admin is forbidden.",
    )
    vehicle_type: VehicleType | None = Field(
        default=None,
        description="Optional vehicle type used when registering with the rider role.",
    )

    @field_validator("full_name")
    @classmethod
    def strip_full_name(cls, value: str) -> str:
        trimmed = value.strip()
        if len(trimmed) < 2:
            raise ValueError("Full name must be at least 2 characters")
        return trimmed

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return normalize_email(value)

    @field_validator("phone_number")
    @classmethod
    def strip_phone(cls, value: str) -> str:
        trimmed = value.strip()
        if len(trimmed) < 8:
            raise ValueError("Phone number must be at least 8 characters")
        return trimmed


class LoginRequest(BaseModel):
    """Email + password login payload."""

    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return normalize_email(value)


class TokenResponse(BaseModel):
    """JWT access token paired with the authenticated user's safe profile."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserResponse
