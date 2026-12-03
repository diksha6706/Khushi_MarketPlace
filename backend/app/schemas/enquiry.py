"""Diamond enquiry and quotation Pydantic schemas."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.diamond import (
    DiamondClarity,
    DiamondColor,
    DiamondListingStatus,
    DiamondOrigin,
    DiamondShape,
)
from app.models.enquiry import EnquiryStatus, EnquiryType, QuotationStatus
from app.schemas.business import AuditLogOut


def _strip_required_text(value: str, *, field_name: str, min_len: int) -> str:
    cleaned = value.strip()
    if len(cleaned) < min_len:
        raise ValueError(
            f"Field '{field_name}' must be at least {min_len} non-whitespace characters."
        )
    return cleaned


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class EnquiryCreateRequest(BaseModel):
    """Buyer request to open a structured enquiry on a published diamond."""

    model_config = ConfigDict(extra="forbid")

    diamond_id: uuid.UUID
    buyer_business_id: uuid.UUID | None = None
    enquiry_type: EnquiryType = EnquiryType.PRICE_QUOTE
    requested_quantity: int = Field(default=1, ge=1, le=1000)
    subject: str = Field(min_length=3, max_length=160)
    buyer_notes: str = Field(min_length=5, max_length=2000)
    target_price_per_carat: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        le=Decimal("9999999999.9999"),
    )

    @field_validator("subject")
    @classmethod
    def validate_subject(cls, value: str) -> str:
        return _strip_required_text(value, field_name="subject", min_len=3)

    @field_validator("buyer_notes")
    @classmethod
    def validate_notes(cls, value: str) -> str:
        return _strip_required_text(value, field_name="buyer_notes", min_len=5)


class QuotationCreateRequest(BaseModel):
    """Supplier Owner/Manager request to issue or revise a formal diamond quotation."""

    model_config = ConfigDict(extra="forbid")

    quoted_price_per_carat: Decimal = Field(
        gt=Decimal("0"),
        le=Decimal("9999999999.9999"),
    )
    currency: str = Field(default="INR", min_length=3, max_length=3)
    valid_until: datetime
    payment_terms: str | None = Field(default=None, max_length=500)
    delivery_timeline: str | None = Field(default=None, max_length=160)
    supplier_notes: str | None = Field(default=None, max_length=2000)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned.isalpha() or len(cleaned) != 3:
            raise ValueError("Currency must be a 3-letter ISO 4217 code.")
        return cleaned

    @field_validator("valid_until")
    @classmethod
    def validate_valid_until(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(
                "valid_until must include an explicit timezone offset (e.g., Z or +05:30)."
            )
        normalized = value.astimezone(UTC)
        now = datetime.now(UTC)
        if normalized <= now:
            raise ValueError("valid_until must be in the future.")
        if normalized > now + timedelta(days=90):
            raise ValueError("valid_until cannot exceed 90 days from now.")
        return normalized

    @field_validator("payment_terms", "delivery_timeline", "supplier_notes")
    @classmethod
    def clean_optional_fields(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


class BuyerQuoteResponseRequest(BaseModel):
    """Buyer decision accepting or declining the active quotation."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["accepted", "declined"]
    response_notes: str | None = Field(default=None, max_length=1000)

    @field_validator("response_notes")
    @classmethod
    def clean_response_notes(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


class EnquiryCloseRequest(BaseModel):
    """Buyer or supplier request to close an enquiry with an explicit reason."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        return _strip_required_text(value, field_name="reason", min_len=5)


class QuotationOut(BaseModel):
    """Immutable supplier quotation record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    enquiry_id: uuid.UUID
    version: int
    currency: str
    quoted_price_per_carat: Decimal
    quoted_total_price: Decimal
    valid_until: datetime
    payment_terms: str | None
    delivery_timeline: str | None
    supplier_notes: str | None
    status: QuotationStatus
    buyer_response_notes: str | None
    responded_at: datetime | None
    created_at: datetime


class EnquiryDiamondSnapshotOut(BaseModel):
    """Public-safe diamond summary attached to enquiry responses."""

    id: uuid.UUID
    sku: str
    title: str
    origin_type: DiamondOrigin
    shape: DiamondShape
    carat: Decimal
    color: DiamondColor
    clarity: DiamondClarity
    currency: str
    price_per_carat: Decimal
    total_price: Decimal
    quantity_available: int
    is_available: bool
    listing_status: DiamondListingStatus


class DiamondEnquiryOut(BaseModel):
    """Privacy-preserving diamond enquiry view for buyer, supplier, and admin."""

    id: uuid.UUID
    enquiry_code: str
    diamond_id: uuid.UUID
    supplier_profile_id: uuid.UUID
    supplier_display_name: str
    supplier_origin_hub: str | None
    buyer_kind: Literal["collector", "b2b_buyer"]
    buyer_display_name: str
    buyer_business_id: uuid.UUID | None
    enquiry_type: EnquiryType
    requested_quantity: int
    subject: str
    buyer_notes: str
    target_price_per_carat: Decimal | None
    status: EnquiryStatus
    closed_reason: str | None
    accepted_at: datetime | None
    declined_at: datetime | None
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    active_quotation: QuotationOut | None = None
    diamond: EnquiryDiamondSnapshotOut


class EnquiryListResponse(BaseModel):
    """Paginated enquiry list response."""

    items: list[DiamondEnquiryOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class EnquiryDetailOut(BaseModel):
    """Detailed enquiry view with full chronological quotation version history."""

    enquiry: DiamondEnquiryOut
    quotations: list[QuotationOut] = Field(default_factory=list)


class AdminEnquiryDetailOut(BaseModel):
    """Admin oversight view including immutable audit history."""

    enquiry: DiamondEnquiryOut
    quotations: list[QuotationOut] = Field(default_factory=list)
    audit_history: list[AuditLogOut] = Field(default_factory=list)
