"""Authentication and user account schemas."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models.user import PlatformRole, UserStatus


class RegisterRequest(BaseModel):
    """Public registration request (admin role is never self-assigned)."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=150)
    phone: str | None = Field(default=None, max_length=32)
    role: Literal["customer", "supplier"] = "customer"

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, value: str) -> str:
        has_letter = any(ch.isalpha() for ch in value)
        has_digit = any(ch.isdigit() for ch in value)
        if not (has_letter and has_digit):
            raise ValueError("Password must contain at least one letter and one number.")
        return value

    @field_validator("full_name")
    @classmethod
    def normalize_full_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Full name must be at least 2 characters.")
        return cleaned


class LoginRequest(BaseModel):
    """Email and password login request."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserPublic(BaseModel):
    """Public-safe user representation excluding password hashes."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    full_name: str
    phone: str | None
    role: PlatformRole
    status: UserStatus
    is_email_verified: bool
    created_at: datetime


class AuthTokenResponse(BaseModel):
    """Response returned on login or access-token refresh."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserPublic


class UserStatusUpdateRequest(BaseModel):
    """Admin request to update a user's lifecycle status."""

    status: UserStatus


class AdminUserListResponse(BaseModel):
    """Paginated list of platform users for admin oversight."""

    items: list[UserPublic]
    total: int
    page: int
    page_size: int
    total_pages: int


class ChangePasswordRequest(BaseModel):
    """Authenticated password update request verifying current password."""

    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def validate_new_pw(cls, value: str) -> str:
        has_letter = any(ch.isalpha() for ch in value)
        has_digit = any(ch.isdigit() for ch in value)
        if not (has_letter and has_digit):
            raise ValueError(
                "Password must contain at least one letter and one number."
            )
        return value


class UserSessionOut(BaseModel):
    """Sanitized active refresh session record without token hashes."""

    id: uuid.UUID
    user_agent: str | None
    ip_address: str | None
    expires_at: datetime
    created_at: datetime
    is_current: bool = False
