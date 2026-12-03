"""Supplier verification profile, KYC document, and admin review schemas."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.models.supplier import (
    SupplierDocumentReviewStatus,
    SupplierDocumentType,
    SupplierVerificationStatus,
)
from app.schemas.business import AuditLogOut


class SupplierProfileUpsertRequest(BaseModel):
    """Create or update a supplier verification profile and business credentials."""

    display_name: str = Field(min_length=2, max_length=255)
    years_in_business: int | None = Field(default=None, ge=0, le=250)
    specialties: str | None = Field(default=None, max_length=500)
    origin_hub: str | None = Field(default=None, max_length=150)
    trade_membership_body: str | None = Field(default=None, max_length=150)
    trade_membership_number: str | None = Field(default=None, max_length=100)
    kyc_summary_notes: str | None = Field(default=None, max_length=2000)

    # Business credentials synced onto the linked BusinessAccount
    registration_number: str | None = Field(default=None, max_length=100)
    tax_id: str | None = Field(default=None, max_length=100)
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, max_length=32)
    address_line1: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=120)
    state: str | None = Field(default=None, max_length=120)
    postal_code: str | None = Field(default=None, max_length=32)


class SupplierDocumentOut(BaseModel):
    """Public metadata for a supplier KYC document."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    supplier_profile_id: uuid.UUID
    document_type: SupplierDocumentType
    original_filename: str
    mime_type: str
    file_size_bytes: int
    sha256_checksum: str
    review_status: SupplierDocumentReviewStatus
    reviewed_at: datetime | None
    created_at: datetime


class SupplierProfileOut(BaseModel):
    """Supplier verification status and business summary."""

    id: uuid.UUID
    business_account_id: uuid.UUID
    legal_name: str
    display_name: str
    registration_number: str | None
    tax_id: str | None
    contact_email: str | None
    contact_phone: str | None
    address_line1: str | None = None
    city: str | None
    state: str | None = None
    postal_code: str | None = None
    country: str
    years_in_business: int | None
    specialties: str | None
    origin_hub: str | None
    trade_membership_body: str | None
    trade_membership_number: str | None
    kyc_summary_notes: str | None
    verification_status: SupplierVerificationStatus
    submitted_at: datetime | None
    reviewed_at: datetime | None
    status_reason: str | None
    document_count: int = 0
    created_at: datetime
    updated_at: datetime


class SupplierDetailOut(BaseModel):
    """Full supplier verification record with KYC documents and audit history."""

    supplier: SupplierProfileOut
    documents: list[SupplierDocumentOut]
    audit_history: list[AuditLogOut]


class SupplierDocumentDownloadResponse(BaseModel):
    """Short-lived presigned URL for retrieving a supplier KYC document."""

    document_id: uuid.UUID
    download_url: str
    expires_in: int
    filename: str
    mime_type: str


class SupplierDocumentDeleteResponse(BaseModel):
    """Explicit deletion result reporting DB commit and storage cleanup outcome."""

    document_id: uuid.UUID
    db_deleted: bool = True
    storage_deleted: bool
    warning: str | None = None


class AdminSupplierReviewRequest(BaseModel):
    """Admin approval, rejection, or suspension decision for a supplier."""

    decision: Literal["approved", "rejected", "suspended"]
    status_reason: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_reason(self):
        if self.decision in ("rejected", "suspended"):
            if not self.status_reason or len(self.status_reason.strip()) < 5:
                raise ValueError(
                    "A clear status_reason (at least 5 characters) is required when rejecting or suspending."
                )
        return self


class AdminSupplierListResponse(BaseModel):
    """Paginated list of supplier verification applications for admin review."""

    items: list[SupplierProfileOut]
    total: int
    page: int
    page_size: int
    total_pages: int
