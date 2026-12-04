"""Razorpay-compatible PaymentProvider structural adapter (zero live calls without explicit credentials & authorization)."""

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from decimal import Decimal
import hashlib
import hmac
import json
import uuid

from app.core.config import Settings
from app.core.payments.base import (
    PaymentIntentRequest,
    PaymentIntentResponse,
    PaymentProviderDisabledError,
    PaymentProviderError,
    ProviderPaymentStatusResult,
    ProviderRefundResult,
    RefundCreateRequest,
    VerifiedWebhookEvent,
    WebhookSignatureError,
)
from app.core.payments.sandbox import _sanitize_json_value


def _paise_to_decimal(paise_val) -> Decimal | None:
    if paise_val is None:
        return None
    if isinstance(paise_val, bool) or not isinstance(paise_val, int):
        raise PaymentProviderError(
            code="invalid_webhook_payload",
            message="Razorpay amount must be integer paise.",
            retryable=False,
        )
    if paise_val <= 0:
        raise PaymentProviderError(
            code="invalid_webhook_payload",
            message="Razorpay amount must be greater than zero.",
            retryable=False,
        )
    return (Decimal(paise_val) / Decimal("100")).quantize(Decimal("0.01"))


class RazorpayPaymentProvider:
    """Structural Razorpay gateway adapter implementing raw-body HMAC verification, paise normalization, and safe fail-closed execution."""

    SIGNATURE_HEADER = "x-razorpay-signature"

    def __init__(
        self,
        *,
        settings: Settings,
        transport: Callable[[str, str, dict], dict] | None = None,
    ) -> None:
        self._key_id = (getattr(settings, "RAZORPAY_KEY_ID", None) or "").strip()
        self._key_secret = (getattr(settings, "RAZORPAY_KEY_SECRET", None) or "").strip()
        self._webhook_secret = (
            getattr(settings, "RAZORPAY_WEBHOOK_SECRET", None)
            or settings.payment_webhook_secret_effective
            or ""
        ).strip()
        self._live_authorized = bool(
            getattr(settings, "PAYMENT_LIVE_MODE_ENABLED", False)
        )
        self._tolerance_seconds = getattr(
            settings, "PAYMENT_WEBHOOK_TOLERANCE_SECONDS", 300
        )
        self._transport = transport

    @property
    def provider_name(self) -> str:
        return "razorpay"

    @property
    def is_sandbox(self) -> bool:
        return not self._live_authorized

    def _require_ready_transport(self) -> Callable[[str, str, dict], dict]:
        if self._transport is not None:
            return self._transport
        if not self._live_authorized or not self._key_id or not self._key_secret:
            raise PaymentProviderDisabledError(
                "Razorpay live API credentials and PAYMENT_LIVE_MODE_ENABLED=true are required before external calls."
            )
        raise PaymentProviderDisabledError(
            "Direct external Razorpay network execution is disabled until explicit production authorization."
        )

    def sign_webhook_payload(self, raw_body: bytes) -> dict[str, str]:
        if not self._webhook_secret:
            raise PaymentProviderDisabledError("Razorpay webhook secret is missing.")
        digest = hmac.new(
            self._webhook_secret.encode("utf-8"), raw_body, hashlib.sha256
        ).hexdigest()
        return {self.SIGNATURE_HEADER: digest}

    def create_payment_intent(
        self, req: PaymentIntentRequest
    ) -> PaymentIntentResponse:
        transport = self._require_ready_transport()
        amount_paise = int((req.amount * Decimal("100")).quantize(Decimal("1")))
        body = {
            "amount": amount_paise,
            "currency": req.currency.upper(),
            "receipt": req.order_number,
            "notes": {
                "order_id": str(req.order_id),
                "attempt_id": str(req.attempt_id),
                "idempotency_key": req.idempotency_key,
            },
        }
        res = transport("POST", "/v1/orders", body)
        provider_order_id = str(res.get("id") or "").strip()
        if not provider_order_id:
            raise PaymentProviderError(
                code="invalid_gateway_response",
                message="Razorpay order creation returned no order ID.",
                retryable=True,
            )
        return PaymentIntentResponse(
            provider=self.provider_name,
            provider_order_id=provider_order_id,
            client_action_payload={
                "mode": "razorpay",
                "razorpay_order_id": provider_order_id,
                "key_id": self._key_id,
                "amount": amount_paise,
                "currency": req.currency.upper(),
                "attempt_id": str(req.attempt_id),
            },
        )

    def verify_and_parse_webhook(
        self,
        *,
        raw_body: bytes,
        headers: Mapping[str, str],
        now: datetime | None = None,
    ) -> VerifiedWebhookEvent:
        if not self._webhook_secret:
            raise PaymentProviderDisabledError("Razorpay webhook secret is not set.")
        norm_headers = {str(k).lower(): str(v) for k, v in headers.items()}
        provided_sig = (norm_headers.get(self.SIGNATURE_HEADER) or "").strip()
        if not provided_sig:
            raise WebhookSignatureError("Missing X-Razorpay-Signature header.")

        expected_sig = hmac.new(
            self._webhook_secret.encode("utf-8"), raw_body, hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected_sig, provided_sig):
            raise WebhookSignatureError("Invalid Razorpay webhook signature.")

        try:
            data = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PaymentProviderError(
                code="invalid_webhook_payload",
                message="Malformed Razorpay webhook JSON body.",
                retryable=False,
            ) from exc
        if not isinstance(data, dict):
            raise PaymentProviderError(
                code="invalid_webhook_payload",
                message="Razorpay webhook payload must be a JSON object.",
                retryable=False,
            )

        event_type = str(data.get("event") or "").strip()
        event_id = str(
            norm_headers.get("x-razorpay-event-id") or data.get("event_id") or ""
        ).strip()
        if not event_id or not event_type:
            raise PaymentProviderError(
                code="invalid_webhook_payload",
                message="Razorpay webhook must contain event_id and event.",
                retryable=False,
            )

        ref_now = now or datetime.now(UTC)
        created_ts = data.get("created_at")
        if created_ts is not None:
            if isinstance(created_ts, bool) or not isinstance(created_ts, int):
                raise PaymentProviderError(
                    code="invalid_webhook_payload",
                    message="Razorpay webhook created_at must be an integer timestamp.",
                    retryable=False,
                )
            occurred_at = datetime.fromtimestamp(created_ts, tz=UTC)
            if abs((ref_now - occurred_at).total_seconds()) > self._tolerance_seconds:
                raise WebhookSignatureError("Razorpay webhook timestamp outside tolerance window.")
        else:
            occurred_at = ref_now

        payment_entity = (
            ((data.get("payload") or {}).get("payment") or {}).get("entity") or {}
        )
        refund_entity = (
            ((data.get("payload") or {}).get("refund") or {}).get("entity") or {}
        )
        order_entity = (
            ((data.get("payload") or {}).get("order") or {}).get("entity") or {}
        )
        notes = (
            payment_entity.get("notes")
            or refund_entity.get("notes")
            or order_entity.get("notes")
            or {}
        )

        attempt_id: uuid.UUID | None = None
        if notes.get("attempt_id"):
            try:
                attempt_id = uuid.UUID(str(notes["attempt_id"]))
            except ValueError as exc:
                raise PaymentProviderError(
                    code="invalid_webhook_payload",
                    message="Invalid attempt_id in Razorpay webhook notes.",
                    retryable=False,
                ) from exc

        normalized_event_map = {
            "payment.authorized": "payment.authorized",
            "payment.captured": "payment.captured",
            "payment.failed": "payment.failed",
            "payment.voided": "payment.voided",
            "payment.cancelled": "payment.cancelled",
            "order.cancelled": "payment.cancelled",
            "order.paid": "payment.captured",
            "refund.processed": "refund.processed",
            "refund.failed": "refund.failed",
        }
        canonical_event = normalized_event_map.get(event_type, event_type)
        entity_for_amount = (
            refund_entity
            if canonical_event in {"refund.processed", "refund.failed"} and refund_entity
            else payment_entity
        )
        raw_amount = entity_for_amount.get("amount")
        raw_currency = entity_for_amount.get("currency")

        return VerifiedWebhookEvent(
            provider=self.provider_name,
            provider_event_id=event_id,
            event_type=canonical_event,
            attempt_id=attempt_id,
            provider_order_id=(
                str(
                    payment_entity.get("order_id")
                    or order_entity.get("id")
                    or ""
                ).strip()
                or None
            ),
            provider_payment_id=(
                str(
                    payment_entity.get("id")
                    or refund_entity.get("payment_id")
                    or ""
                ).strip()
                or None
            ),
            provider_refund_id=(
                str(refund_entity.get("id")).strip()
                if refund_entity.get("id")
                else None
            ),
            captured_amount=_paise_to_decimal(raw_amount),
            captured_currency=(
                str(raw_currency).strip().upper() if raw_currency else None
            ),
            failure_code=(
                str(payment_entity.get("error_code") or refund_entity.get("error_code") or "").strip()[:64]
                or None
            ),
            failure_reason=(
                str(payment_entity.get("error_description") or refund_entity.get("error_description") or "").strip()[:500]
                or None
            ),
            occurred_at=occurred_at,
            sanitized_payload=_sanitize_json_value(data),
        )

    def fetch_payment_status(
        self,
        *,
        attempt_id: uuid.UUID,
        provider_order_id: str | None = None,
        provider_payment_id: str | None = None,
    ) -> ProviderPaymentStatusResult:
        transport = self._require_ready_transport()
        res = transport(
            "GET",
            f"/v1/orders/{provider_order_id or ''}/payments",
            {"attempt_id": str(attempt_id)},
        )
        # Support Razorpay collection response `{ "entity": "collection", "items": [...] }` or direct payment dict
        selected = res
        if isinstance(res, dict) and isinstance(res.get("items"), list):
            items = [it for it in res["items"] if isinstance(it, dict)]
            priority = {
                "refunded": 5,
                "captured": 4,
                "authorized": 3,
                "created": 2,
                "failed": 1,
                "voided": 0,
                "cancelled": 0,
            }
            items.sort(key=lambda it: priority.get(str(it.get("status") or "").lower(), -1), reverse=True)
            selected = items[0] if items else {}

        raw_status = str(selected.get("status") or "not_found").lower()
        status_map = {
            "created": "pending",
            "authorized": "authorized",
            "captured": "captured",
            "failed": "failed",
            "refunded": "captured",
            "voided": "cancelled",
            "cancelled": "cancelled",
        }
        return ProviderPaymentStatusResult(
            provider=self.provider_name,
            status=status_map.get(raw_status, "not_found"),
            attempt_id=attempt_id,
            provider_order_id=str(selected.get("order_id") or provider_order_id or "") or None,
            provider_payment_id=str(selected.get("id") or provider_payment_id or "") or None,
            captured_amount=_paise_to_decimal(selected.get("amount")),
            captured_currency=(
                str(selected.get("currency")).strip().upper()
                if selected.get("currency")
                else None
            ),
            failure_code=selected.get("error_code"),
            failure_reason=selected.get("error_description"),
        )

    def create_refund(self, req: RefundCreateRequest) -> ProviderRefundResult:
        transport = self._require_ready_transport()
        amount_paise = int((req.amount * Decimal("100")).quantize(Decimal("1")))
        res = transport(
            "POST",
            f"/v1/payments/{req.provider_payment_id}/refund",
            {
                "amount": amount_paise,
                "notes": {
                    "refund_id": str(req.refund_id),
                    "idempotency_key": req.idempotency_key,
                    "reason": req.reason,
                },
            },
        )
        raw_st = str(res.get("status") or "pending").lower()
        return ProviderRefundResult(
            provider=self.provider_name,
            status="succeeded" if raw_st == "processed" else ("failed" if raw_st == "failed" else "pending"),
            provider_refund_id=str(res.get("id") or "") or None,
            provider_payment_id=req.provider_payment_id,
            amount=req.amount,
            currency=req.currency.upper(),
            failure_code=res.get("error_code"),
            failure_reason=res.get("error_description"),
        )

    def fetch_refund_status(
        self,
        *,
        refund_id: uuid.UUID,
        idempotency_key: str,
        provider_refund_id: str | None = None,
    ) -> ProviderRefundResult:
        transport = self._require_ready_transport()
        res = transport(
            "GET",
            f"/v1/refunds/{provider_refund_id or ''}",
            {"refund_id": str(refund_id), "idempotency_key": idempotency_key},
        )
        raw_st = str(res.get("status") or "not_found").lower()
        status_map = {
            "processed": "succeeded",
            "pending": "pending",
            "failed": "failed",
        }
        return ProviderRefundResult(
            provider=self.provider_name,
            status=status_map.get(raw_st, "not_found"),
            provider_refund_id=str(res.get("id") or provider_refund_id or "") or None,
            provider_payment_id=res.get("payment_id"),
            amount=_paise_to_decimal(res.get("amount")),
            currency=str(res.get("currency")).upper() if res.get("currency") else None,
            failure_code=res.get("error_code"),
            failure_reason=res.get("error_description"),
        )
