"""Stage 5.2.1 Order creation, pricing snapshot, and buyer query Pydantic schemas."""

from datetime import datetime
from decimal import Decimal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.order import (
    OrderItemSourceType,
    OrderPaymentStatus,
    OrderStatus,
    ReservationStatus,
    SupplierFulfilmentStatus,
)


def _strip_required(value: str, *, field_name: str, min_len: int) -> str:
    cleaned = value.strip()
    if len(cleaned) < min_len:
        raise ValueError(
            f"Field '{field_name}' must be at least {min_len} non-whitespace characters."
        )
    return cleaned


def _strip_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class ShippingAddressIn(BaseModel):
    """Validated shipping address snapshot captured at checkout."""

    model_config = ConfigDict(extra="forbid")

    recipient_name: str = Field(min_length=2, max_length=150)
    phone: str = Field(min_length=7, max_length=32)
    address_line1: str = Field(min_length=3, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str = Field(min_length=2, max_length=120)
    state: str | None = Field(default=None, max_length=120)
    postal_code: str = Field(min_length=3, max_length=32)
    country: str = Field(default="IN", min_length=2, max_length=2)

    @field_validator("recipient_name")
    @classmethod
    def validate_recipient(cls, value: str) -> str:
        return _strip_required(value, field_name="recipient_name", min_len=2)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        return _strip_required(value, field_name="phone", min_len=7)

    @field_validator("address_line1")
    @classmethod
    def validate_line1(cls, value: str) -> str:
        return _strip_required(value, field_name="address_line1", min_len=3)

    @field_validator("city")
    @classmethod
    def validate_city(cls, value: str) -> str:
        return _strip_required(value, field_name="city", min_len=2)

    @field_validator("postal_code")
    @classmethod
    def validate_postal_code(cls, value: str) -> str:
        return _strip_required(value, field_name="postal_code", min_len=3)

    @field_validator("address_line2", "state")
    @classmethod
    def clean_optional(cls, value: str | None) -> str | None:
        return _strip_optional(value)

    @field_validator("country")
    @classmethod
    def normalize_country(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned.isalpha() or len(cleaned) != 2:
            raise ValueError("Country must be a 2-letter ISO code.")
        return cleaned


class OrderCreateItemIn(BaseModel):
    """Single diamond line item for direct catalogue or accepted-quotation order creation."""

    model_config = ConfigDict(extra="forbid")

    source_type: OrderItemSourceType
    diamond_id: uuid.UUID
    quotation_id: uuid.UUID | None = None
    quantity: int | None = Field(default=None, ge=1, le=1000)

    @model_validator(mode="after")
    def validate_source_fields(self):
        if self.source_type == OrderItemSourceType.CATALOGUE:
            if self.quotation_id is not None:
                raise ValueError(
                    "quotation_id cannot be supplied for catalogue order items."
                )
            if self.quantity is None:
                self.quantity = 1
        elif self.source_type == OrderItemSourceType.QUOTATION:
            if self.quotation_id is None:
                raise ValueError(
                    "quotation_id is required when source_type is 'quotation'."
                )
        return self


class OrderCreateRequest(BaseModel):
    """Buyer checkout request creating a multi-supplier order with reservations."""

    model_config = ConfigDict(extra="forbid")

    buyer_business_id: uuid.UUID | None = None
    items: list[OrderCreateItemIn] = Field(min_length=1, max_length=25)
    shipping_address: ShippingAddressIn

    @model_validator(mode="after")
    def reject_duplicate_lines(self):
        diamond_ids = [item.diamond_id for item in self.items]
        if len(set(diamond_ids)) != len(diamond_ids):
            raise ValueError(
                "Duplicate diamond_id entries in a single order are not supported; combine quantities into one line."
            )
        quotation_ids = [item.quotation_id for item in self.items if item.quotation_id]
        if len(set(quotation_ids)) != len(quotation_ids):
            raise ValueError("Duplicate quotation_id entries are not allowed.")
        return self


class OrderCancelRequest(BaseModel):
    """Buyer request to cancel an unpaid pending_payment order."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        return _strip_required(value, field_name="reason", min_len=5)


class OrderItemOut(BaseModel):
    """Immutable order item snapshot returned to authorized buyers."""

    id: uuid.UUID
    supplier_order_id: uuid.UUID
    diamond_id: uuid.UUID
    source_type: OrderItemSourceType
    enquiry_id: uuid.UUID | None
    quotation_id: uuid.UUID | None
    sku_snapshot: str
    title_snapshot: str
    origin_type_snapshot: str
    shape_snapshot: str
    carat_snapshot: Decimal
    color_snapshot: str
    clarity_snapshot: str
    currency: str
    unit_price_per_carat: Decimal
    unit_total_price: Decimal
    quantity: int
    line_total: Decimal
    reservation_status: ReservationStatus | None = None
    reservation_expires_at: datetime | None = None


class BuyerSupplierOrderOut(BaseModel):
    """Supplier-wise sub-order view returned to buyers without private supplier KYC or internal fee math."""

    id: uuid.UUID
    sub_order_number: str
    supplier_profile_id: uuid.UUID
    supplier_display_name: str
    supplier_origin_hub: str | None
    fulfilment_status: SupplierFulfilmentStatus
    currency: str
    gross_amount: Decimal
    tracking_number: str | None = None
    carrier_name: str | None = None
    fulfilment_notes: str | None = None
    confirmed_at: datetime | None = None
    packed_at: datetime | None = None
    shipped_at: datetime | None = None
    delivered_at: datetime | None = None
    completed_at: datetime | None = None
    cancelled_at: datetime | None
    cancellation_reason: str | None
    items: list[OrderItemOut]


class OrderOut(BaseModel):
    """Full buyer order view across all supplier sub-orders."""

    id: uuid.UUID
    order_number: str
    buyer_business_id: uuid.UUID | None
    buyer_kind: str
    buyer_display_name: str
    currency: str
    subtotal_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    order_status: OrderStatus
    payment_status: OrderPaymentStatus
    shipping_snapshot: dict
    reservation_expires_at: datetime
    cancelled_at: datetime | None
    cancellation_reason: str | None
    created_at: datetime
    updated_at: datetime
    supplier_orders: list[BuyerSupplierOrderOut]


class OrderSummaryOut(BaseModel):
    """Summary item for paginated buyer order listing."""

    id: uuid.UUID
    order_number: str
    buyer_business_id: uuid.UUID | None
    buyer_kind: str
    buyer_display_name: str
    currency: str
    subtotal_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    order_status: OrderStatus
    payment_status: OrderPaymentStatus
    supplier_count: int
    item_count: int
    reservation_expires_at: datetime
    created_at: datetime
    updated_at: datetime


class OrderListResponse(BaseModel):
    """Paginated buyer order response."""

    items: list[OrderSummaryOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class SupplierSubOrderOut(BaseModel):
    """Supplier-scoped sub-order view including commission breakdown, shipping snapshot, and tracking."""

    id: uuid.UUID
    sub_order_number: str
    order_id: uuid.UUID
    order_number: str
    order_status: OrderStatus
    payment_status: OrderPaymentStatus
    buyer_display_name: str
    buyer_kind: str
    fulfilment_status: SupplierFulfilmentStatus
    currency: str
    gross_amount: Decimal
    commission_rate: Decimal
    commission_amount: Decimal
    supplier_net_amount: Decimal
    shipping_snapshot: dict
    tracking_number: str | None
    carrier_name: str | None
    fulfilment_notes: str | None
    confirmed_at: datetime | None
    packed_at: datetime | None
    shipped_at: datetime | None
    delivered_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    cancellation_reason: str | None
    created_at: datetime
    updated_at: datetime
    items: list[OrderItemOut]


class SupplierSubOrderListResponse(BaseModel):
    """Paginated supplier fulfilment sub-orders."""

    items: list[SupplierSubOrderOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class SupplierFulfilmentAdvanceRequest(BaseModel):
    """Supplier action advancing a paid sub-order through fulfilment stages."""

    model_config = ConfigDict(extra="forbid")

    target_status: SupplierFulfilmentStatus
    carrier_name: str | None = Field(default=None, max_length=128)
    tracking_number: str | None = Field(default=None, max_length=128)
    fulfilment_notes: str | None = Field(default=None, max_length=1000)

    @field_validator("carrier_name", "tracking_number", "fulfilment_notes")
    @classmethod
    def clean_opt(cls, value: str | None) -> str | None:
        return _strip_optional(value)
