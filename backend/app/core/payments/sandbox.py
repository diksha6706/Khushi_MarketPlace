"""Sandbox and fail-closed Disabled payment provider implementations."""

from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import threading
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

_SENSITIVE_KEY_MARKERS = (
    "card",
    "pan",
    "cvv",
    "cvc",
    "expiry",
    "pin",
    "password",
    "secret",
    "authorization",
    "signature",
    "bank_account",
    "account_number",
    "routing",
    "ifsc",
)


def _sanitize_json_value(value):
    """Recursively strip sensitive payment instrument or auth fields before DB/log storage."""
    if isinstance(value, dict):
        cleaned = {}
        for k, v in value.items():
            key_lower = str(k).strip().lower()
            if any(marker in key_lower for marker in _SENSITIVE_KEY_MARKERS):
                continue
            cleaned[str(k)] = _sanitize_json_value(v)
        return cleaned
    if isinstance(value, list):
        return [_sanitize_json_value(item) for item in value]
    return value


def _deterministic_token(prefix: str, seed: str) -> str:
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
    return f"{prefix}_{digest}"


def _parse_optional_uuid(raw_value) -> uuid.UUID | None:
    if not raw_value:
        return None
    try:
        return uuid.UUID(str(raw_value))
    except (ValueError, TypeError):
        return None


_MAX_NUMERIC_14_2 = Decimal("999999999999.99")


def _parse_optional_decimal(raw_value) -> Decimal | None:
    """Parse optional webhook monetary amount strictly matching Numeric(14, 2) > 0."""
    if raw_value is None or raw_value == "":
        return None
    if isinstance(raw_value, bool):
        raise PaymentProviderError(
            code="invalid_webhook_payload",
            message="Webhook amount must be a numeric decimal value.",
            retryable=False,
        )
    try:
        val = Decimal(str(raw_value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise PaymentProviderError(
            code="invalid_webhook_payload",
            message="Webhook amount must be a valid decimal number.",
            retryable=False,
        ) from exc

    if not val.is_finite():
        raise PaymentProviderError(
            code="invalid_webhook_payload",
            message="Webhook amount must be a finite decimal value.",
            retryable=False,
        )
    if val <= Decimal("0.00"):
        raise PaymentProviderError(
            code="invalid_webhook_payload",
            message="Webhook amount must be greater than zero.",
            retryable=False,
        )
    if val > _MAX_NUMERIC_14_2:
        raise PaymentProviderError(
            code="invalid_webhook_payload",
            message="Webhook amount exceeds maximum supported precision (Numeric(14,2)).",
            retryable=False,
        )
    normalized = val.normalize()
    exponent = normalized.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise PaymentProviderError(
            code="invalid_webhook_payload",
            message="Webhook amount supports at most 2 decimal places.",
            retryable=False,
        )
    return val.quantize(Decimal("0.01"))


class DisabledPaymentProvider:
    """Fail-closed provider active in production until a live gateway is approved."""

    @property
    def provider_name(self) -> str:
        return "disabled"

    @property
    def is_sandbox(self) -> bool:
        return False

    def create_payment_intent(
        self, req: PaymentIntentRequest
    ) -> PaymentIntentResponse:
        raise PaymentProviderDisabledError()

    def verify_and_parse_webhook(
        self,
        *,
        raw_body: bytes,
        headers: Mapping[str, str],
        now: datetime | None = None,
    ) -> VerifiedWebhookEvent:
        raise PaymentProviderDisabledError()

    def fetch_payment_status(
        self,
        *,
        attempt_id: uuid.UUID,
        provider_order_id: str | None = None,
        provider_payment_id: str | None = None,
    ) -> ProviderPaymentStatusResult:
        raise PaymentProviderDisabledError()

    def create_refund(self, req: RefundCreateRequest) -> ProviderRefundResult:
        raise PaymentProviderDisabledError()

    def fetch_refund_status(
        self,
        *,
        refund_id: uuid.UUID,
        idempotency_key: str,
        provider_refund_id: str | None = None,
    ) -> ProviderRefundResult:
        raise PaymentProviderDisabledError()


class SandboxPaymentProvider:
    """Deterministic dev/test-only payment adapter using raw-body HMAC-SHA256 verification."""

    SIGNATURE_HEADER = "x-khushi-signature"

    def __init__(self, *, settings: Settings) -> None:
        if settings.APP_ENV.strip().lower() == "production":
            raise RuntimeError(
                "SandboxPaymentProvider cannot be instantiated when APP_ENV=production."
            )
        secret = settings.payment_webhook_secret_effective
        if not secret or len(secret) < 16:
            raise ValueError(
                "Sandbox PAYMENT_WEBHOOK_SECRET must be at least 16 characters."
            )
        self._webhook_secret = secret
        self._tolerance_seconds = settings.PAYMENT_WEBHOOK_TOLERANCE_SECONDS
        self._lock = threading.Lock()
        self._intents_by_idempotency: dict[str, PaymentIntentResponse] = {}
        self._payment_outcomes: dict[uuid.UUID, ProviderPaymentStatusResult] = {}
        self._refunds_by_idempotency: dict[str, ProviderRefundResult] = {}
        self._programmed_refund_outcomes: dict[
            str, ProviderRefundResult | Exception
        ] = {}

    @property
    def provider_name(self) -> str:
        return "sandbox"

    @property
    def is_sandbox(self) -> bool:
        return True

    def _evict_if_full(self, store: dict) -> None:
        if len(store) >= 1024:
            store.clear()

    def sign_webhook_payload(
        self, raw_body: bytes, *, timestamp: int | None = None
    ) -> dict[str, str]:
        """Compute deterministic HMAC-SHA256 signature headers over exact raw request bytes."""
        ts = int(timestamp if timestamp is not None else datetime.now(UTC).timestamp())
        signed_message = f"{ts}.".encode("utf-8") + raw_body
        digest = hmac.new(
            self._webhook_secret.encode("utf-8"),
            signed_message,
            hashlib.sha256,
        ).hexdigest()
        return {
            "X-Khushi-Signature": f"t={ts},v1={digest}",
            "X-Khushi-Timestamp": str(ts),
        }

    def set_payment_outcome(
        self, attempt_id: uuid.UUID, result: ProviderPaymentStatusResult
    ) -> None:
        """Test helper to pre-program deterministic fetch_payment_status outcomes."""
        with self._lock:
            self._evict_if_full(self._payment_outcomes)
            self._payment_outcomes[attempt_id] = result

    def set_refund_outcome(
        self, idempotency_key: str, outcome: ProviderRefundResult | Exception
    ) -> None:
        """Test helper to simulate refund timeouts, async pending states, or errors."""
        with self._lock:
            self._evict_if_full(self._programmed_refund_outcomes)
            self._programmed_refund_outcomes[idempotency_key] = outcome

    def create_payment_intent(
        self, req: PaymentIntentRequest
    ) -> PaymentIntentResponse:
        cache_key = f"{req.order_id}:{req.idempotency_key}"
        with self._lock:
            existing = self._intents_by_idempotency.get(cache_key)
            if existing is not None:
                return existing

            provider_order_id = _deterministic_token(
                "sbx_ord", f"{req.order_id}:{req.attempt_id}:{req.idempotency_key}"
            )
            response = PaymentIntentResponse(
                provider=self.provider_name,
                provider_order_id=provider_order_id,
                client_action_payload={
                    "mode": "sandbox",
                    "provider_order_id": provider_order_id,
                    "attempt_id": str(req.attempt_id),
                    "order_number": req.order_number,
                    "amount": str(req.amount),
                    "currency": req.currency,
                },
            )
            self._evict_if_full(self._intents_by_idempotency)
            self._intents_by_idempotency[cache_key] = response
            self._evict_if_full(self._payment_outcomes)
            self._payment_outcomes.setdefault(
                req.attempt_id,
                ProviderPaymentStatusResult(
                    provider=self.provider_name,
                    status="pending",
                    attempt_id=req.attempt_id,
                    provider_order_id=provider_order_id,
                    provider_payment_id=None,
                    captured_amount=None,
                    captured_currency=None,
                    failure_code=None,
                    failure_reason=None,
                ),
            )
            return response

    def _parse_and_verify_signature(
        self,
        *,
        raw_body: bytes,
        headers: Mapping[str, str],
        now: datetime | None,
    ) -> None:
        normalized_headers = {str(k).lower(): str(v) for k, v in headers.items()}
        sig_header = normalized_headers.get(self.SIGNATURE_HEADER)
        if not sig_header:
            raise WebhookSignatureError("Missing webhook signature header.")

        parts: dict[str, str] = {}
        for segment in sig_header.split(","):
            if "=" not in segment:
                raise WebhookSignatureError("Malformed webhook signature header.")
            k, v = segment.split("=", 1)
            parts[k.strip()] = v.strip()

        raw_ts = parts.get("t")
        provided_v1 = parts.get("v1")
        if not raw_ts or not provided_v1:
            raise WebhookSignatureError("Incomplete webhook signature components.")

        try:
            ts = int(raw_ts)
        except ValueError as exc:
            raise WebhookSignatureError("Invalid webhook signature timestamp.") from exc

        current_ts = int((now or datetime.now(UTC)).timestamp())
        if abs(current_ts - ts) > self._tolerance_seconds:
            raise WebhookSignatureError(
                "Webhook timestamp exceeded replay tolerance window."
            )

        signed_message = f"{ts}.".encode("utf-8") + raw_body
        expected_v1 = hmac.new(
            self._webhook_secret.encode("utf-8"),
            signed_message,
            hashlib.sha256,
        ).hexdigest()

        if not hmac.compare_digest(expected_v1, provided_v1):
            raise WebhookSignatureError("Webhook HMAC signature verification failed.")

    def verify_and_parse_webhook(
        self,
        *,
        raw_body: bytes,
        headers: Mapping[str, str],
        now: datetime | None = None,
    ) -> VerifiedWebhookEvent:
        self._parse_and_verify_signature(raw_body=raw_body, headers=headers, now=now)

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PaymentProviderError(
                code="invalid_webhook_payload",
                message="Webhook body must be valid UTF-8 JSON.",
                retryable=False,
            ) from exc

        if not isinstance(payload, dict):
            raise PaymentProviderError(
                code="invalid_webhook_payload",
                message="Webhook payload must be a JSON object.",
                retryable=False,
            )

        event_id = str(payload.get("event_id") or "").strip()
        event_type = str(payload.get("event_type") or "").strip()
        if not event_id or not event_type:
            raise PaymentProviderError(
                code="invalid_webhook_payload",
                message="Webhook payload must contain event_id and event_type.",
                retryable=False,
            )

        attempt_id = _parse_optional_uuid(payload.get("attempt_id"))
        provider_order_id = (
            str(payload["provider_order_id"]).strip()
            if payload.get("provider_order_id")
            else None
        )
        provider_payment_id = (
            str(payload["provider_payment_id"]).strip()
            if payload.get("provider_payment_id")
            else None
        )
        provider_refund_id = (
            str(payload["provider_refund_id"]).strip()
            if payload.get("provider_refund_id")
            else None
        )
        captured_amount = _parse_optional_decimal(payload.get("amount"))
        captured_currency = (
            str(payload["currency"]).strip().upper()
            if payload.get("currency")
            else None
        )
        failure_code = (
            str(payload["failure_code"]).strip()[:64]
            if payload.get("failure_code")
            else None
        )
        failure_reason = (
            str(payload["failure_reason"]).strip()[:500]
            if payload.get("failure_reason")
            else None
        )

        occurred_at = datetime.now(UTC)
        if payload.get("occurred_at"):
            try:
                parsed_dt = datetime.fromisoformat(str(payload["occurred_at"]))
                occurred_at = (
                    parsed_dt.replace(tzinfo=UTC)
                    if parsed_dt.tzinfo is None
                    else parsed_dt.astimezone(UTC)
                )
            except ValueError:
                occurred_at = datetime.now(UTC)

        sanitized = _sanitize_json_value(payload)

        if attempt_id is not None:
            with self._lock:
                self._evict_if_full(self._payment_outcomes)
                existing_outcome = self._payment_outcomes.get(attempt_id)
                id_conflict = existing_outcome is not None and (
                    (
                        provider_order_id is not None
                        and existing_outcome.provider_order_id is not None
                        and provider_order_id != existing_outcome.provider_order_id
                    )
                    or (
                        provider_payment_id is not None
                        and existing_outcome.provider_payment_id is not None
                        and provider_payment_id != existing_outcome.provider_payment_id
                    )
                )
                if not id_conflict:
                    resolved_provider_order_id = provider_order_id or (
                        existing_outcome.provider_order_id
                        if existing_outcome is not None
                        else None
                    )
                    resolved_provider_payment_id = provider_payment_id or (
                        existing_outcome.provider_payment_id
                        if existing_outcome is not None
                        else None
                    )
                    if event_type == "payment.captured":
                        self._payment_outcomes[attempt_id] = ProviderPaymentStatusResult(
                            provider=self.provider_name,
                            status="captured",
                            attempt_id=attempt_id,
                            provider_order_id=resolved_provider_order_id,
                            provider_payment_id=resolved_provider_payment_id,
                            captured_amount=captured_amount,
                            captured_currency=captured_currency,
                            failure_code=None,
                            failure_reason=None,
                        )
                    elif event_type == "payment.authorized" and (
                        existing_outcome is None
                        or existing_outcome.status in {"pending", "authorized", "not_found"}
                    ):
                        self._payment_outcomes[attempt_id] = ProviderPaymentStatusResult(
                            provider=self.provider_name,
                            status="authorized",
                            attempt_id=attempt_id,
                            provider_order_id=resolved_provider_order_id,
                            provider_payment_id=resolved_provider_payment_id,
                            captured_amount=None,
                            captured_currency=None,
                            failure_code=None,
                            failure_reason=None,
                        )
                    elif event_type == "payment.failed" and (
                        existing_outcome is None or existing_outcome.status != "captured"
                    ):
                        self._payment_outcomes[attempt_id] = ProviderPaymentStatusResult(
                            provider=self.provider_name,
                            status="failed",
                            attempt_id=attempt_id,
                            provider_order_id=resolved_provider_order_id,
                            provider_payment_id=resolved_provider_payment_id,
                            captured_amount=None,
                            captured_currency=None,
                            failure_code=failure_code,
                            failure_reason=failure_reason,
                        )
                    elif event_type in {"payment.cancelled", "payment.voided"} and (
                        existing_outcome is None or existing_outcome.status != "captured"
                    ):
                        self._payment_outcomes[attempt_id] = ProviderPaymentStatusResult(
                            provider=self.provider_name,
                            status="cancelled",
                            attempt_id=attempt_id,
                            provider_order_id=resolved_provider_order_id,
                            provider_payment_id=resolved_provider_payment_id,
                            captured_amount=None,
                            captured_currency=None,
                            failure_code=failure_code or "payment_cancelled",
                            failure_reason=failure_reason,
                        )

        return VerifiedWebhookEvent(
            provider=self.provider_name,
            provider_event_id=event_id,
            event_type=event_type,
            attempt_id=attempt_id,
            provider_order_id=provider_order_id,
            provider_payment_id=provider_payment_id,
            provider_refund_id=provider_refund_id,
            captured_amount=captured_amount,
            captured_currency=captured_currency,
            failure_code=failure_code,
            failure_reason=failure_reason,
            occurred_at=occurred_at,
            sanitized_payload=sanitized,
        )

    def fetch_payment_status(
        self,
        *,
        attempt_id: uuid.UUID,
        provider_order_id: str | None = None,
        provider_payment_id: str | None = None,
    ) -> ProviderPaymentStatusResult:
        with self._lock:
            stored = self._payment_outcomes.get(attempt_id)
            if stored is not None:
                return stored
        return ProviderPaymentStatusResult(
            provider=self.provider_name,
            status="not_found",
            attempt_id=attempt_id,
            provider_order_id=provider_order_id,
            provider_payment_id=provider_payment_id,
            captured_amount=None,
            captured_currency=None,
            failure_code=None,
            failure_reason=None,
        )

    def create_refund(self, req: RefundCreateRequest) -> ProviderRefundResult:
        with self._lock:
            programmed = self._programmed_refund_outcomes.pop(
                req.idempotency_key, None
            )
            if isinstance(programmed, Exception):
                raise programmed
            if programmed is not None:
                self._evict_if_full(self._refunds_by_idempotency)
                self._refunds_by_idempotency[req.idempotency_key] = programmed
                return programmed

            existing = self._refunds_by_idempotency.get(req.idempotency_key)
            if existing is not None:
                return existing

            provider_refund_id = _deterministic_token(
                "sbx_ref", f"{req.idempotency_key}:{req.provider_payment_id}"
            )
            result = ProviderRefundResult(
                provider=self.provider_name,
                status="succeeded",
                provider_refund_id=provider_refund_id,
                provider_payment_id=req.provider_payment_id,
                amount=req.amount,
                currency=req.currency,
                failure_code=None,
                failure_reason=None,
            )
            self._evict_if_full(self._refunds_by_idempotency)
            self._refunds_by_idempotency[req.idempotency_key] = result
            return result

    def fetch_refund_status(
        self,
        *,
        refund_id: uuid.UUID,
        idempotency_key: str,
        provider_refund_id: str | None = None,
    ) -> ProviderRefundResult:
        with self._lock:
            stored = self._refunds_by_idempotency.get(idempotency_key)
            if stored is not None:
                return stored
        return ProviderRefundResult(
            provider=self.provider_name,
            status="not_found",
            provider_refund_id=provider_refund_id,
            provider_payment_id=None,
            amount=None,
            currency=None,
            failure_code=None,
            failure_reason=None,
        )
