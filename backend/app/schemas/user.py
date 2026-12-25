"""Pydantic v2 schemas for User entities."""

import re
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import AccountStatus, UserRole

_EMAIL_REGEX = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class UserBase(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=150)
    email: str = Field(..., min_length=5, max_length=255)
    phone_number: str = Field(..., min_length=8, max_length=20)
    role: UserRole

    @field_validator("email")
    @classmethod
    def validate_email_format(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not _EMAIL_REGEX.match(normalized):
            raise ValueError("Invalid email address format")
        return normalized


class UserCreate(UserBase):
    """Input schema for future user registration (password never stored raw)."""

    password: str = Field(..., min_length=8, max_length=128)


class UserResponse(UserBase):
    """ORM-compatible user response schema excluding password_hash."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    account_status: AccountStatus
    created_at: datetime
    updated_at: datetime
