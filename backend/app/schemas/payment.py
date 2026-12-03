"""Stage 5.2.2 Step 4: Payment, webhook, reconciliation, and admin refund Pydantic schemas."""

from datetime import datetime
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict

from app.models.order import OrderPaymentStatus, OrderStatus
from app.models.payment import (
    PaymentAttemptStatus,
    PaymentRefundStatus,
    PaymentWebhookProcessingStatus,
)


class PaymentInitiateRequest(BaseModel):
    """Strict empty initiation payload (amount, currency, and status are derived server-side)."""

    model_config = ConfigDict(extra="forbid")


class PaymentReconcileRequest(BaseModel):
    """Optional attempt selector for out-of-band payment status reconciliation."""

    model_config = ConfigDict(extra="forbid")

    attempt_id: uuid.UUID | None = None


class AdminRefundDispatchRequest(BaseModel):
    """Explicit admin dispatch/confirmation payload for pending/failed/anomaly refunds."""

    model_config = ConfigDict(extra="forbid")

    confirm_anomaly_refund: bool = False


class BuyerPaymentAttemptOut(BaseModel):
    """Sanitized buyer-facing payment attempt representation."""

    id: uuid.UUID
    order_id: uuid.UUID
    provider: str
    currency: str
    amount: Decimal
    captured_amount: Decimal | None
    captured_currency: str | None
    status: PaymentAttemptStatus
    provider_order_id: str | None
    client_action_payload: dict | None = None
    failure_code: str | None
    failure_reason: str | None
    initiated_at: datetime
    expires_at: datetime
    authorized_at: datetime | None
    captured_at: datetime | None
    failed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class BuyerPaymentRefundOut(BaseModel):
    """Sanitized buyer-facing compensating refund summary."""

    id: uuid.UUID
    order_id: uuid.UUID
    payment_attempt_id: uuid.UUID
    currency: str
    amount: Decimal
    reason: str
    status: PaymentRefundStatus
    failure_reason: str | None
    processed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class BuyerOrderPaymentStatusOut(BaseModel):
    """Sanitized buyer payment overview across an order's attempts and refunds."""

    order_id: uuid.UUID
    order_number: str
    order_status: OrderStatus
    payment_status: OrderPaymentStatus
    currency: str
    total_amount: Decimal
    reservation_expires_at: datetime
    attempts: list[BuyerPaymentAttemptOut]
    refunds: list[BuyerPaymentRefundOut]


class PaymentReconciliationOut(BaseModel):
    """Result of authenticated outside-lock payment reconciliation."""

    order_id: uuid.UUID
    order_number: str
    order_status: OrderStatus
    payment_status: OrderPaymentStatus
    attempt: BuyerPaymentAttemptOut


class PaymentWebhookAckOut(BaseModel):
    """Minimal acknowledgment returned after raw-body signature verification and atomic handling."""

    received: bool
    status: Literal["processed", "duplicate", "ignored", "unmatched", "failed"]
    event_id: str


class AdminPaymentAttemptOut(BaseModel):
    """Admin oversight view of a payment attempt without internal keys/fingerprints."""

    id: uuid.UUID
    order_id: uuid.UUID
    buyer_user_id: uuid.UUID
    provider: str
    currency: str
    amount: Decimal
    captured_amount: Decimal | None
    captured_currency: str | None
    status: PaymentAttemptStatus
    provider_order_id: str | None
    provider_payment_id: str | None
    failure_code: str | None
    failure_reason: str | None
    anomaly_reason: str | None
    initiated_at: datetime
    expires_at: datetime
    authorized_at: datetime | None
    captured_at: datetime | None
    failed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AdminPaymentRefundOut(BaseModel):
    """Admin oversight view of a durable refund record."""

    id: uuid.UUID
    order_id: uuid.UUID
    order_number: str | None = None
    payment_attempt_id: uuid.UUID
    provider: str
    currency: str
    amount: Decimal
    reason: str
    status: PaymentRefundStatus
    provider_refund_id: str | None
    attempt_count: int
    last_dispatched_at: datetime | None
    failure_reason: str | None
    initiated_by_user_id: uuid.UUID | None
    processed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AdminPaymentWebhookEventOut(BaseModel):
    """Admin oversight view of allowlisted webhook event logs (never raw payloads)."""

    id: uuid.UUID
    provider: str
    provider_event_id: str
    event_type: str
    payment_attempt_id: uuid.UUID | None
    order_id: uuid.UUID | None
    signature_verified: bool
    payload_sha256: str
    sanitized_payload: dict
    processing_status: PaymentWebhookProcessingStatus
    processing_error: str | None
    received_at: datetime
    processed_at: datetime | None
    created_at: datetime


class AdminPaymentRefundListResponse(BaseModel):
    """Paginated admin refund queue response."""

    items: list[AdminPaymentRefundOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class AdminOrderPaymentDetailOut(BaseModel):
    """Complete admin payment diagnostic view for a single order."""

    order_id: uuid.UUID
    order_number: str
    order_status: OrderStatus
    payment_status: OrderPaymentStatus
    currency: str
    total_amount: Decimal
    reservation_expires_at: datetime
    attempts: list[AdminPaymentAttemptOut]
    refunds: list[AdminPaymentRefundOut]
    webhook_events: list[AdminPaymentWebhookEventOut]
