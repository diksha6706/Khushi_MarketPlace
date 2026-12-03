"""Payment provider interface contract, normalized DTOs, and safe exceptions."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol, runtime_checkable
import uuid


class PaymentProviderError(Exception):
    """Base domain exception raised by payment providers without leaking secrets."""

    def __init__(self, *, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class PaymentProviderDisabledError(PaymentProviderError):
    """Raised when online payments are disabled in the active environment."""

    def __init__(
        self,
        message: str = "Online payments are currently disabled in this environment.",
    ) -> None:
        super().__init__(code="payments_disabled", message=message, retryable=False)


class WebhookSignatureError(PaymentProviderError):
    """Raised when a webhook lacks a valid signature or fails replay checks."""

    def __init__(self, message: str = "Invalid webhook signature.") -> None:
        super().__init__(
            code="invalid_webhook_signature", message=message, retryable=False
        )


@dataclass(frozen=True, slots=True)
class PaymentIntentRequest:
    """Normalized request to create a payment intent for an existing Order."""

    attempt_id: uuid.UUID
    order_id: uuid.UUID
    order_number: str
    amount: Decimal
    currency: str
    idempotency_key: str


@dataclass(frozen=True, slots=True)
class PaymentIntentResponse:
    """Provider payment intent response containing safe non-secret checkout data."""

    provider: str
    provider_order_id: str
    client_action_payload: dict


@dataclass(frozen=True, slots=True)
class VerifiedWebhookEvent:
    """Normalized webhook event parsed strictly after raw-body signature verification."""

    provider: str
    provider_event_id: str
    event_type: str
    attempt_id: uuid.UUID | None
    provider_order_id: str | None
    provider_payment_id: str | None
    provider_refund_id: str | None
    captured_amount: Decimal | None
    captured_currency: str | None
    failure_code: str | None
    failure_reason: str | None
    occurred_at: datetime
    sanitized_payload: dict


@dataclass(frozen=True, slots=True)
class ProviderPaymentStatusResult:
    """Normalized status returned when reconciling an attempt directly with provider."""

    provider: str
    status: Literal[
        "pending", "authorized", "captured", "failed", "cancelled", "not_found"
    ]
    attempt_id: uuid.UUID | None
    provider_order_id: str | None
    provider_payment_id: str | None
    captured_amount: Decimal | None
    captured_currency: str | None
    failure_code: str | None
    failure_reason: str | None


@dataclass(frozen=True, slots=True)
class RefundCreateRequest:
    """Normalized request to dispatch an idempotent refund for a captured payment."""

    refund_id: uuid.UUID
    payment_attempt_id: uuid.UUID
    provider_payment_id: str
    amount: Decimal
    currency: str
    idempotency_key: str
    reason: str


@dataclass(frozen=True, slots=True)
class ProviderRefundResult:
    """Normalized refund creation or status-check outcome."""

    provider: str
    status: Literal["pending", "processing", "succeeded", "failed", "not_found"]
    provider_refund_id: str | None
    provider_payment_id: str | None
    amount: Decimal | None
    currency: str | None
    failure_code: str | None
    failure_reason: str | None


@runtime_checkable
class PaymentProvider(Protocol):
    """Contract implemented by all payment gateway adapters."""

    @property
    def provider_name(self) -> str: ...

    @property
    def is_sandbox(self) -> bool: ...

    def create_payment_intent(
        self, req: PaymentIntentRequest
    ) -> PaymentIntentResponse: ...

    def verify_and_parse_webhook(
        self,
        *,
        raw_body: bytes,
        headers: Mapping[str, str],
        now: datetime | None = None,
    ) -> VerifiedWebhookEvent: ...

    def fetch_payment_status(
        self,
        *,
        attempt_id: uuid.UUID,
        provider_order_id: str | None = None,
        provider_payment_id: str | None = None,
    ) -> ProviderPaymentStatusResult: ...

    def create_refund(self, req: RefundCreateRequest) -> ProviderRefundResult: ...

    def fetch_refund_status(
        self,
        *,
        refund_id: uuid.UUID,
        idempotency_key: str,
        provider_refund_id: str | None = None,
    ) -> ProviderRefundResult: ...
