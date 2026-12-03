"""Business account, onboarding, membership, and admin review schemas."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.models.business import (
    BusinessMembershipRole,
    BusinessType,
    MembershipStatus,
    OnboardingStatus,
)
from app.models.document import DocumentReviewStatus
from app.schemas.document import DocumentOut


def _validate_http_url(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    lower = cleaned.lower()
    if not (lower.startswith("https://") or lower.startswith("http://")):
        raise ValueError("Website URL must use http:// or https:// scheme.")
    return cleaned


class BusinessCreateRequest(BaseModel):
    """Request to create a business account (creator becomes Owner)."""

    account_type: BusinessType
    legal_name: str = Field(min_length=2, max_length=255)
    trade_name: str | None = Field(default=None, max_length=255)
    registration_number: str | None = Field(default=None, max_length=100)
    tax_id: str | None = Field(default=None, max_length=100)
    country: str = Field(default="IN", min_length=2, max_length=2)
    default_currency: str = Field(default="INR", min_length=3, max_length=3)
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, max_length=32)
    website: str | None = Field(default=None, max_length=255)
    address_line1: str | None = Field(default=None, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=120)
    state: str | None = Field(default=None, max_length=120)
    postal_code: str | None = Field(default=None, max_length=32)

    @field_validator("country")
    @classmethod
    def normalize_country(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned.isalpha() or len(cleaned) != 2:
            raise ValueError("Country must be a 2-letter ISO country code.")
        return cleaned

    @field_validator("website")
    @classmethod
    def validate_website(cls, value: str | None) -> str | None:
        return _validate_http_url(value)

    @field_validator("default_currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned.isalpha() or len(cleaned) != 3:
            raise ValueError("Currency must be a 3-letter ISO 4217 code.")
        return cleaned


class BusinessOnboardingUpdateRequest(BaseModel):
    """Update business profile & contact details prior to approval."""

    legal_name: str | None = Field(default=None, min_length=2, max_length=255)
    trade_name: str | None = Field(default=None, max_length=255)
    registration_number: str | None = Field(default=None, max_length=100)
    tax_id: str | None = Field(default=None, max_length=100)
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, max_length=32)
    website: str | None = Field(default=None, max_length=255)
    address_line1: str | None = Field(default=None, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=120)
    state: str | None = Field(default=None, max_length=120)
    postal_code: str | None = Field(default=None, max_length=32)
    country: str | None = Field(default=None, min_length=2, max_length=2)
    default_currency: str | None = Field(default=None, min_length=3, max_length=3)

    @field_validator("country")
    @classmethod
    def normalize_country(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        if not cleaned.isalpha() or len(cleaned) != 2:
            raise ValueError("Country must be a 2-letter ISO country code.")
        return cleaned

    @field_validator("website")
    @classmethod
    def validate_website(cls, value: str | None) -> str | None:
        return _validate_http_url(value)

    @field_validator("default_currency")
    @classmethod
    def normalize_currency(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        if not cleaned.isalpha() or len(cleaned) != 3:
            raise ValueError("Currency must be a 3-letter ISO 4217 code.")
        return cleaned

    @model_validator(mode="after")
    def reject_explicit_null_required_fields(self):
        for field_name in ("legal_name", "country", "default_currency"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"Field '{field_name}' cannot be null.")
        return self


class BusinessMemberAddRequest(BaseModel):
    """Owner request to add an existing registered user to a business."""

    email: EmailStr
    member_role: BusinessMembershipRole = BusinessMembershipRole.BUYER


class BusinessMemberUpdateRequest(BaseModel):
    """Owner request to update a member's business role or membership status."""

    member_role: BusinessMembershipRole | None = None
    status: MembershipStatus | None = None


class BusinessMemberOut(BaseModel):
    """Business membership response item."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    business_account_id: uuid.UUID
    user_id: uuid.UUID
    user_email: EmailStr
    user_full_name: str
    member_role: BusinessMembershipRole
    status: MembershipStatus
    created_at: datetime


class BusinessAccountOut(BaseModel):
    """Business account response with onboarding status and caller's role."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    account_type: BusinessType
    legal_name: str
    trade_name: str | None
    registration_number: str | None
    tax_id: str | None
    country: str
    default_currency: str
    contact_email: EmailStr | None
    contact_phone: str | None
    website: str | None
    address_line1: str | None
    address_line2: str | None
    city: str | None
    state: str | None
    postal_code: str | None
    onboarding_status: OnboardingStatus
    submitted_at: datetime | None
    reviewed_at: datetime | None
    rejection_reason: str | None
    is_active: bool
    my_role: BusinessMembershipRole | None = None
    document_count: int | None = None
    created_at: datetime


class AuditLogOut(BaseModel):
    """Audit event item for onboarding verification history."""

    id: uuid.UUID
    actor_user_id: uuid.UUID | None
    actor_email: str | None = None
    action: str
    entity_type: str
    entity_id: uuid.UUID
    details: dict
    created_at: datetime


class BusinessOnboardingDetailOut(BaseModel):
    """Complete onboarding detail view including documents and audit trail."""

    business: BusinessAccountOut
    documents: list[DocumentOut]
    audit_history: list[AuditLogOut]


class DocumentReviewDecision(BaseModel):
    """Optional per-document review decision during admin verification."""

    document_id: uuid.UUID
    review_status: DocumentReviewStatus
    review_notes: str | None = Field(default=None, max_length=500)


class AdminBusinessReviewRequest(BaseModel):
    """Admin review decision for a submitted business onboarding application."""

    decision: Literal["under_review", "approved", "rejected"]
    rejection_reason: str | None = Field(default=None, max_length=2000)
    document_decisions: list[DocumentReviewDecision] | None = None

    @model_validator(mode="after")
    def validate_rejection_reason(self):
        if self.decision == "rejected":
            if not self.rejection_reason or len(self.rejection_reason.strip()) < 5:
                raise ValueError(
                    "A clear rejection_reason (at least 5 characters) is required when rejecting."
                )
        return self


class AdminBusinessListResponse(BaseModel):
    """Paginated list of business onboarding applications for admin review."""

    items: list[BusinessAccountOut]
    total: int
    page: int
    page_size: int
    total_pages: int
