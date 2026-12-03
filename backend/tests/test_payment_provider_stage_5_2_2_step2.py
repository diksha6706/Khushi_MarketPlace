"""Stage 5.2.2 Step 2: PaymentProvider contract, DI registry, and SandboxPaymentProvider tests."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
import uuid

import pytest

from app.core.config import Settings
from app.core.payments import (
    DisabledPaymentProvider,
    PaymentIntentRequest,
    PaymentProvider,
    PaymentProviderDisabledError,
    PaymentProviderError,
    ProviderRefundResult,
    RefundCreateRequest,
    SandboxPaymentProvider,
    WebhookSignatureError,
    clear_payment_provider_cache,
    get_payment_provider,
)
from app.main import app


def _sandbox_settings(**overrides) -> Settings:
    base = dict(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL="postgresql+psycopg://diksha6706@127.0.0.1:5432/khushi_marketplace_test",
        JWT_SECRET_KEY="test_only_secret_key_that_is_over_32_characters_long",
        PAYMENT_PROVIDER="sandbox",
        PAYMENT_WEBHOOK_SECRET="sandbox_test_webhook_secret_at_least_32_chars",
        PAYMENT_WEBHOOK_TOLERANCE_SECONDS=300,
    )
    base.update(overrides)
    return Settings(**base)


def test_production_forbids_sandbox_and_uses_disabled_provider():
    """Production mode always resolves to DisabledPaymentProvider and blocks Sandbox instantiation."""
    clear_payment_provider_cache()
    prod_settings = Settings(
        _env_file=None,
        APP_ENV="production",
        DATABASE_URL="postgresql+psycopg://user:pass@db:5432/khushi_prod",
        CORS_ORIGINS="https://exchange.khushi.in",
        JWT_SECRET_KEY="x9K#mP2$vL8@nQ4!wR7^tY1&zB5*cF3%hJ6",
        S3_BUCKET_NAME="khushi-prod-private-docs",
    )
    provider = get_payment_provider(settings=prod_settings)
    assert isinstance(provider, PaymentProvider)
    assert isinstance(provider, DisabledPaymentProvider)
    assert provider.provider_name == "disabled"
    assert provider.is_sandbox is False

    # Production settings fail-fast if PAYMENT_PROVIDER=sandbox is explicitly configured
    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            APP_ENV="production",
            DATABASE_URL="postgresql+psycopg://user:pass@db:5432/khushi_prod",
            CORS_ORIGINS="https://exchange.khushi.in",
            JWT_SECRET_KEY="x9K#mP2$vL8@nQ4!wR7^tY1&zB5*cF3%hJ6",
            S3_BUCKET_NAME="khushi-prod-private-docs",
            PAYMENT_PROVIDER="sandbox",
        ).validate_production_ready()

    # Direct SandboxPaymentProvider instantiation refuses APP_ENV=production
    with pytest.raises(RuntimeError):
        SandboxPaymentProvider(settings=prod_settings)

    # All DisabledPaymentProvider contract methods fail closed cleanly
    attempt_id = uuid.uuid4()
    order_id = uuid.uuid4()
    with pytest.raises(PaymentProviderDisabledError):
        provider.create_payment_intent(
            PaymentIntentRequest(
                attempt_id=attempt_id,
                order_id=order_id,
                order_number="KH-ORD-PROD1",
                amount=Decimal("100000.00"),
                currency="INR",
                idempotency_key="prod-disabled-01",
            )
        )
    with pytest.raises(PaymentProviderDisabledError):
        provider.verify_and_parse_webhook(raw_body=b"{}", headers={})
    with pytest.raises(PaymentProviderDisabledError):
        provider.fetch_payment_status(attempt_id=attempt_id)
    with pytest.raises(PaymentProviderDisabledError):
        provider.create_refund(
            RefundCreateRequest(
                refund_id=uuid.uuid4(),
                payment_attempt_id=attempt_id,
                provider_payment_id="pay_123",
                amount=Decimal("100000.00"),
                currency="INR",
                idempotency_key="ref-disabled-01",
                reason="late_capture_after_expiry",
            )
        )
    with pytest.raises(PaymentProviderDisabledError):
        provider.fetch_refund_status(
            refund_id=uuid.uuid4(), idempotency_key="ref-disabled-01"
        )


def test_sandbox_provider_deterministic_intents_refunds_and_caching():
    """Sandbox provider creates deterministic IDs, caches cleanly per worker, and supports DI overrides."""
    clear_payment_provider_cache()
    settings = _sandbox_settings()
    p1 = get_payment_provider(settings=settings)
    p2 = get_payment_provider(settings=settings)
    assert p1 is p2
    assert isinstance(p1, PaymentProvider)
    assert isinstance(p1, SandboxPaymentProvider)
    assert p1.provider_name == "sandbox"
    assert p1.is_sandbox is True

    attempt_id = uuid.uuid4()
    order_id = uuid.uuid4()
    req = PaymentIntentRequest(
        attempt_id=attempt_id,
        order_id=order_id,
        order_number="KH-ORD-SBX1",
        amount=Decimal("250000.00"),
        currency="INR",
        idempotency_key="sbx-intent-key-01",
    )
    res1 = p1.create_payment_intent(req)
    res2 = p1.create_payment_intent(req)
    assert res1 == res2
    assert res1.provider == "sandbox"
    assert res1.provider_order_id.startswith("sbx_ord_")
    assert res1.client_action_payload["amount"] == "250000.00"

    status_before = p1.fetch_payment_status(
        attempt_id=attempt_id, provider_order_id=res1.provider_order_id
    )
    assert status_before.status == "pending"

    # Deterministic idempotent refund creation + status lookup + simulated timeout retry
    ref_req = RefundCreateRequest(
        refund_id=uuid.uuid4(),
        payment_attempt_id=attempt_id,
        provider_payment_id="sbx_pay_abc123",
        amount=Decimal("250000.00"),
        currency="INR",
        idempotency_key="refund-sbx-key-01",
        reason="late_capture_after_expiry",
    )
    p1.set_refund_outcome(
        ref_req.idempotency_key,
        PaymentProviderError(code="timeout", message="Timed out.", retryable=True),
    )
    with pytest.raises(PaymentProviderError):
        p1.create_refund(ref_req)

    # Next retry with identical idempotency key succeeds deterministically
    ref_res1 = p1.create_refund(ref_req)
    ref_res2 = p1.create_refund(ref_req)
    assert ref_res1 == ref_res2
    assert ref_res1.status == "succeeded"
    assert ref_res1.provider_refund_id.startswith("sbx_ref_")

    fetched_ref = p1.fetch_refund_status(
        refund_id=ref_req.refund_id, idempotency_key=ref_req.idempotency_key
    )
    assert fetched_ref == ref_res1

    # Verify dependency_overrides compatibility
    custom = DisabledPaymentProvider()
    app.dependency_overrides[get_payment_provider] = lambda: custom
    try:
        assert app.dependency_overrides[get_payment_provider]() is custom
    finally:
        app.dependency_overrides.clear()


def test_sandbox_webhook_raw_body_hmac_verification_replay_and_pci_sanitization():
    """Webhook verifier binds strictly to unmodified raw_body bytes, enforces replay TTL, and strips sensitive keys."""
    clear_payment_provider_cache()
    provider = SandboxPaymentProvider(settings=_sandbox_settings())
    attempt_id = uuid.uuid4()
    now = datetime(2026, 12, 3, 18, 30, 0, tzinfo=UTC)

    payload = {
        "event_id": "sbx_evt_0001",
        "event_type": "payment.captured",
        "attempt_id": str(attempt_id),
        "provider_order_id": "sbx_ord_999",
        "provider_payment_id": "sbx_pay_999",
        "amount": "575000.00",
        "currency": "inr",
        # Extra sensitive fields that must never survive sanitization
        "card_number": "4111111111111111",
        "cvv": "123",
        "nested": {"upi_pin": "9876", "ok_field": "safe_value"},
    }
    raw_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = provider.sign_webhook_payload(raw_bytes, timestamp=int(now.timestamp()))

    verified = provider.verify_and_parse_webhook(
        raw_body=raw_bytes, headers=headers, now=now
    )
    assert verified.provider_event_id == "sbx_evt_0001"
    assert verified.event_type == "payment.captured"
    assert verified.attempt_id == attempt_id
    assert verified.captured_amount == Decimal("575000.00")
    assert verified.captured_currency == "INR"
    assert "card_number" not in verified.sanitized_payload
    assert "cvv" not in verified.sanitized_payload
    assert "upi_pin" not in verified.sanitized_payload["nested"]
    assert verified.sanitized_payload["nested"]["ok_field"] == "safe_value"

    # Subsequent fetch_payment_status reflects captured state
    assert provider.fetch_payment_status(attempt_id=attempt_id).status == "captured"

    # Modifying even a single whitespace byte invalidates HMAC signature
    tampered_whitespace_bytes = json.dumps(payload, indent=2).encode("utf-8")
    with pytest.raises(WebhookSignatureError):
        provider.verify_and_parse_webhook(
            raw_body=tampered_whitespace_bytes, headers=headers, now=now
        )

    # Missing/wrong signature/expired timestamp fail cleanly
    with pytest.raises(WebhookSignatureError):
        provider.verify_and_parse_webhook(raw_body=raw_bytes, headers={}, now=now)

    with pytest.raises(WebhookSignatureError):
        provider.verify_and_parse_webhook(
            raw_body=raw_bytes,
            headers={"X-Khushi-Signature": f"t={int(now.timestamp())},v1={'0'*64}"},
            now=now,
        )

    expired_now = now + timedelta(seconds=301)
    with pytest.raises(WebhookSignatureError):
        provider.verify_and_parse_webhook(
            raw_body=raw_bytes, headers=headers, now=expired_now
        )

    # Invalid JSON/missing fields under valid signature fail cleanly with PaymentProviderError
    bad_raw = b"not-valid-json"
    bad_headers = provider.sign_webhook_payload(bad_raw, timestamp=int(now.timestamp()))
    with pytest.raises(PaymentProviderError):
        provider.verify_and_parse_webhook(
            raw_body=bad_raw, headers=bad_headers, now=now
        )
