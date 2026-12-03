"""Diamond catalogue, multi-certificate, media, search, and moderation schemas."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.diamond import (
    DiamondClarity,
    DiamondColor,
    DiamondFluorescence,
    DiamondGrade,
    DiamondListingStatus,
    DiamondMediaType,
    DiamondOrigin,
    DiamondShape,
    LabName,
)
from app.schemas.business import AuditLogOut


def _validate_http_url(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    lower = cleaned.lower()
    if not (lower.startswith("https://") or lower.startswith("http://")):
        raise ValueError("URL must use http:// or https:// scheme.")
    return cleaned


class DiamondCertificationCreate(BaseModel):
    """Add a gemological laboratory certificate to a diamond."""

    lab_name: LabName
    certificate_number: str = Field(min_length=3, max_length=64)
    issue_date: date | None = None
    verification_url: str | None = Field(default=None, max_length=512)

    @field_validator("verification_url")
    @classmethod
    def validate_verification_url(cls, value: str | None) -> str | None:
        return _validate_http_url(value)

    @field_validator("certificate_number")
    @classmethod
    def normalize_cert_number(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if len(cleaned) < 3:
            raise ValueError("Certificate number must be at least 3 characters.")
        return cleaned


class DiamondCertificationOut(BaseModel):
    """Certificate details returned on a diamond listing."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    diamond_id: uuid.UUID
    lab_name: LabName
    certificate_number: str
    issue_date: date | None
    verification_url: str | None
    certificate_filename: str | None
    certificate_mime_type: str | None
    certificate_size_bytes: int | None
    has_file: bool = False
    download_url: str | None = None
    created_at: datetime


class DiamondMediaOut(BaseModel):
    """Media item returned on a diamond listing."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    diamond_id: uuid.UUID
    media_type: DiamondMediaType
    original_filename: str
    mime_type: str
    file_size_bytes: int
    sort_order: int
    is_primary: bool
    access_url: str | None = None
    created_at: datetime


class DiamondCreateRequest(BaseModel):
    """Supplier request to create a diamond listing (starts in Draft)."""

    sku: str = Field(min_length=2, max_length=64)
    title: str = Field(min_length=3, max_length=255)
    description: str | None = Field(default=None, max_length=3000)

    origin_type: DiamondOrigin
    shape: DiamondShape
    carat: Decimal = Field(gt=Decimal("0"), le=Decimal("100.000"))
    color: DiamondColor
    clarity: DiamondClarity
    cut: DiamondGrade | None = None
    polish: DiamondGrade
    symmetry: DiamondGrade
    fluorescence: DiamondFluorescence

    measurements_mm: str | None = Field(default=None, max_length=64)
    table_pct: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("100"))
    depth_pct: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("100"))

    currency: str = Field(default="INR", min_length=3, max_length=3)
    price_per_carat: Decimal = Field(
        gt=Decimal("0"), le=Decimal("9999999999.9999")
    )
    total_price: Decimal | None = Field(
        default=None, gt=Decimal("0"), le=Decimal("999999999999.99")
    )
    quantity_available: int = Field(default=1, ge=1, le=1000)

    certifications: list[DiamondCertificationCreate] = Field(default_factory=list)

    @field_validator("sku")
    @classmethod
    def normalize_sku(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if len(cleaned) < 2:
            raise ValueError("SKU must be at least 2 characters.")
        return cleaned

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned.isalpha() or len(cleaned) != 3:
            raise ValueError("Currency must be a 3-letter ISO 4217 code.")
        return cleaned

    @model_validator(mode="after")
    def validate_round_cut(self):
        if self.shape == DiamondShape.ROUND and self.cut is None:
            raise ValueError("Cut grade is required for round brilliant diamonds.")
        return self


class DiamondUpdateRequest(BaseModel):
    """Supplier request to update a Draft or Rejected diamond listing."""

    title: str | None = Field(default=None, min_length=3, max_length=255)
    description: str | None = Field(default=None, max_length=3000)
    origin_type: DiamondOrigin | None = None
    shape: DiamondShape | None = None
    carat: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("100.000"))
    color: DiamondColor | None = None
    clarity: DiamondClarity | None = None
    cut: DiamondGrade | None = None
    polish: DiamondGrade | None = None
    symmetry: DiamondGrade | None = None
    fluorescence: DiamondFluorescence | None = None
    measurements_mm: str | None = Field(default=None, max_length=64)
    table_pct: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("100"))
    depth_pct: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("100"))
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    price_per_carat: Decimal | None = Field(
        default=None, gt=Decimal("0"), le=Decimal("9999999999.9999")
    )
    total_price: Decimal | None = Field(
        default=None, gt=Decimal("0"), le=Decimal("999999999999.99")
    )
    quantity_available: int | None = Field(default=None, ge=1, le=1000)

    @field_validator("currency")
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
        non_nullable = (
            "title",
            "origin_type",
            "shape",
            "carat",
            "color",
            "clarity",
            "polish",
            "symmetry",
            "fluorescence",
            "currency",
            "price_per_carat",
            "quantity_available",
        )
        for field_name in non_nullable:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"Field '{field_name}' cannot be null.")
        return self


class DiamondAvailabilityRequest(BaseModel):
    """Toggle published diamond availability."""

    is_available: bool


class DiamondOut(BaseModel):
    """Diamond listing output with exact Decimal prices and attached certs/media."""

    id: uuid.UUID
    supplier_profile_id: uuid.UUID
    supplier_display_name: str
    supplier_origin_hub: str | None
    sku: str
    title: str
    description: str | None
    origin_type: DiamondOrigin
    shape: DiamondShape
    carat: Decimal
    color: DiamondColor
    clarity: DiamondClarity
    cut: DiamondGrade | None
    polish: DiamondGrade
    symmetry: DiamondGrade
    fluorescence: DiamondFluorescence
    measurements_mm: str | None
    table_pct: Decimal | None
    depth_pct: Decimal | None
    currency: str
    price_per_carat: Decimal
    total_price: Decimal
    quantity_available: int
    sellable_quantity: int = 0
    is_available: bool
    listing_status: DiamondListingStatus
    moderation_reason: str | None
    published_at: datetime | None
    is_demo: bool
    certifications: list[DiamondCertificationOut] = Field(default_factory=list)
    media: list[DiamondMediaOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class DiamondListResponse(BaseModel):
    """Paginated diamond search/catalogue response."""

    items: list[DiamondOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class PublicDiamondOut(BaseModel):
    """Sanitized public diamond catalogue and detail output (no moderation or KYC fields)."""

    id: uuid.UUID
    supplier_profile_id: uuid.UUID
    supplier_display_name: str
    supplier_origin_hub: str | None
    sku: str
    title: str
    description: str | None
    origin_type: DiamondOrigin
    shape: DiamondShape
    carat: Decimal
    color: DiamondColor
    clarity: DiamondClarity
    cut: DiamondGrade | None
    polish: DiamondGrade
    symmetry: DiamondGrade
    fluorescence: DiamondFluorescence
    measurements_mm: str | None
    table_pct: Decimal | None
    depth_pct: Decimal | None
    currency: str
    price_per_carat: Decimal
    total_price: Decimal
    quantity_available: int
    is_available: bool
    listing_status: DiamondListingStatus
    published_at: datetime | None
    certifications: list[DiamondCertificationOut] = Field(default_factory=list)
    media: list[DiamondMediaOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class PublicDiamondListResponse(BaseModel):
    """Paginated public diamond catalogue response."""

    items: list[PublicDiamondOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class DiamondAdminDetailOut(BaseModel):
    """Admin moderation detail view including audit history."""

    diamond: DiamondOut
    audit_history: list[AuditLogOut]


class AdminDiamondModerationRequest(BaseModel):
    """Admin moderation decision for a diamond listing."""

    decision: Literal["published", "rejected", "unavailable"]
    moderation_reason: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_reason(self):
        if self.decision == "rejected":
            if not self.moderation_reason or len(self.moderation_reason.strip()) < 5:
                raise ValueError(
                    "A clear moderation_reason (at least 5 characters) is required when rejecting a listing."
                )
        return self


class SignedAssetUrlResponse(BaseModel):
    """Short-lived presigned URL for a diamond media or certificate file."""

    url: str
    expires_in: int
    filename: str
    mime_type: str


class DiamondAssetDeleteResponse(BaseModel):
    """Explicit deletion result reporting DB commit and storage cleanup outcome."""

    asset_id: uuid.UUID
    db_deleted: bool = True
    storage_deleted: bool
    warning: str | None = None
