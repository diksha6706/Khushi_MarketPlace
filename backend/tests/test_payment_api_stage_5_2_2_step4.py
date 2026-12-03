"""Stage 5.2.2 Step 4: Payment, webhook, reconciliation, and admin refund API tests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
import threading
import uuid

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event, func, select

from app.core.config import Settings, get_settings
from app.core.payments import (
    PaymentProviderError,
    ProviderPaymentStatusResult,
    ProviderRefundResult,
    SandboxPaymentProvider,
    clear_payment_provider_cache,
    get_payment_provider,
)
from app.main import app
from app.models.audit import AuditLog
from app.models.business import (
    BusinessAccount,
    BusinessMembership,
    MembershipStatus,
    OnboardingStatus,
)
from app.models.diamond import Diamond, DiamondListingStatus
from app.models.order import (
    InventoryReservation,
    Order,
    OrderPaymentStatus,
    OrderStatus,
    ReservationStatus,
)
from app.models.payment import (
    PaymentAttempt,
    PaymentAttemptStatus,
    PaymentRefund,
    PaymentRefundStatus,
    PaymentWebhookEvent,
)
from app.services.order_service import expire_stale_order_reservations
from app.services.payment_service import (
    _apply_verified_capture_under_canonical_locks,
    initiate_order_payment,
)
from tests.conftest import TestSessionLocal, test_engine
from tests.test_enquiries_stage_5_1 import (
    _create_b2b_buyer_org,
    _create_published_diamond,
)
from tests.test_orders_stage_5_2_1 import _shipping_payload
from tests.test_security_phase_d import (
    _create_admin_token,
    _register_and_login,
    _setup_approved_supplier,
)


def _sandbox_api_settings(**overrides) -> Settings:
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


def _use_sandbox_provider(settings: Settings | None = None) -> SandboxPaymentProvider:
    clear_payment_provider_cache()
    cfg = settings or _sandbox_api_settings()
    provider = SandboxPaymentProvider(settings=cfg)
    app.dependency_overrides[get_settings] = lambda: cfg
    app.dependency_overrides[get_payment_provider] = lambda: provider
    return provider


def _setup_order_via_api(
    isolated_client,
    db_session,
    *,
    tag: str,
    quantity_available: int = 2,
    order_quantity: int = 1,
    b2b: bool = False,
):
    admin_token = _create_admin_token(
        isolated_client, db_session, email=f"adm_{tag}@khushi.in"
    )
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email=f"sup_{tag}@khushi.in",
        legal_name=f"Supplier {tag} LLP",
        display_name=f"Supplier {tag}",
        admin_token=admin_token,
    )
    diamond_id = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        admin_token=admin_token,
        sku=f"SKU-{tag.upper()}",
        quantity_available=quantity_available,
        carat="2.000",
        price_per_carat="125000.0000",
    )
    buyer_token, buyer_user_dict = _register_and_login(
        isolated_client, email=f"buyer_{tag}@khushi.in"
    )
    buyer_business_id = None
    if b2b:
        org = _create_b2b_buyer_org(
            db_session,
            owner_user_id=uuid.UUID(buyer_user_dict["id"]),
            legal_name=f"Buyer Org {tag} Pvt Ltd",
            onboarding_status=OnboardingStatus.APPROVED,
        )
        buyer_business_id = str(org.id)

    order_payload = {
        "items": [
            {
                "source_type": "catalogue",
                "diamond_id": diamond_id,
                "quantity": order_quantity,
            }
        ],
        "shipping_address": _shipping_payload(),
    }
    if buyer_business_id is not None:
        order_payload["buyer_business_id"] = buyer_business_id

    create_resp = isolated_client.post(
        "/api/v1/orders",
        json=order_payload,
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": f"ord-api-{tag}-{uuid.uuid4()}",
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    order_data = create_resp.json()
    return {
        "order_id": order_data["id"],
        "order_number": order_data["order_number"],
        "total_amount": Decimal(order_data["total_amount"]),
        "currency": order_data["currency"],
        "diamond_id": uuid.UUID(diamond_id),
        "buyer_token": buyer_token,
        "buyer_user_id": buyer_user_dict["id"],
        "sup_token": sup_token,
        "admin_token": admin_token,
    }


def _signed_raw_webhook(
    provider: SandboxPaymentProvider, payload: dict
) -> tuple[bytes, dict[str, str]]:
    raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = {
        **provider.sign_webhook_payload(raw_body),
        "Content-Type": "application/json",
    }
    return raw_body, headers


def test_buyer_payment_initiation_idempotency_auth_privacy_and_validation(
    isolated_client, db_session
):
    """Payment initiation enforces auth, idempotency, strict server amounts, and private field redaction."""
    _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="apiinit", b2b=True)
    other_buyer_token, _ = _register_and_login(
        isolated_client, email="other_buyer_init@khushi.in"
    )

    url = f"/api/v1/orders/{ctx['order_id']}/payments/initiate"

    # Unauthenticated -> 401
    assert (
        isolated_client.post(url, headers={"Idempotency-Key": "pay-unauth-1234"}).status_code
        == 401
    )

    # Missing Idempotency-Key -> 422; invalid short/control keys -> 422
    assert (
        isolated_client.post(
            url, headers={"Authorization": f"Bearer {ctx['buyer_token']}"}
        ).status_code
        == 422
    )
    assert (
        isolated_client.post(
            url,
            headers={
                "Authorization": f"Bearer {ctx['buyer_token']}",
                "Idempotency-Key": "short",
            },
        ).status_code
        == 422
    )

    # Extra client-supplied fields (amount / currency / status) -> 422
    for malicious_body in (
        {"amount": "1.00"},
        {"currency": "USD"},
        {"status": "captured"},
    ):
        assert (
            isolated_client.post(
                url,
                json=malicious_body,
                headers={
                    "Authorization": f"Bearer {ctx['buyer_token']}",
                    "Idempotency-Key": "pay-bad-body-1234",
                },
            ).status_code
            == 422
        )

    # Non-owner buyer, supplier, admin -> 403
    for token in (other_buyer_token, ctx["sup_token"], ctx["admin_token"]):
        assert (
            isolated_client.post(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Idempotency-Key": f"pay-forbid-{uuid.uuid4()}",
                },
            ).status_code
            == 403
        )

    # Valid buyer initiation -> 201, exact DB amount, zero leaked internal secrets/fingerprints
    idem_key = f"pay-api-init-{uuid.uuid4()}"
    init_res = isolated_client.post(
        url,
        json={},
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": idem_key,
        },
    )
    assert init_res.status_code == 201, init_res.text
    body = init_res.json()
    assert Decimal(body["amount"]) == ctx["total_amount"]
    assert body["currency"] == ctx["currency"]
    assert body["status"] == "pending_customer_action"
    assert body["provider"] == "sandbox"
    assert body["client_action_payload"]["mode"] == "sandbox"
    assert "request_fingerprint" not in body
    assert "idempotency_key" not in body

    # Exact idempotent replay -> 200 with same attempt ID
    replay_res = isolated_client.post(
        url,
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": idem_key,
        },
    )
    assert replay_res.status_code == 200
    assert replay_res.json()["id"] == body["id"]

    # New idempotency key while PENDING_CUSTOMER_ACTION is active -> 409
    conflict_res = isolated_client.post(
        url,
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"pay-api-second-{uuid.uuid4()}",
        },
    )
    assert conflict_res.status_code == 409


def test_buyer_payment_status_get_lazy_expiry_and_authorized_read_protection(
    isolated_client, db_session
):
    """GET /orders/{id}/payments enforces RBAC, redacts closed payloads, and never expires AUTHORIZED holds."""
    provider = _use_sandbox_provider()
    ctx_exp = _setup_order_via_api(isolated_client, db_session, tag="getexp")
    ctx_auth = _setup_order_via_api(isolated_client, db_session, tag="getauth")
    other_token, _ = _register_and_login(isolated_client, email="other_get@khushi.in")

    # 1. Expired unpaid order is safely reconciled by GET
    init_exp = isolated_client.post(
        f"/api/v1/orders/{ctx_exp['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx_exp['buyer_token']}",
            "Idempotency-Key": f"pay-getexp-{uuid.uuid4()}",
        },
    )
    assert init_exp.status_code == 201

    order_exp = db_session.get(Order, uuid.UUID(ctx_exp["order_id"]))
    order_exp.reservation_expires_at = datetime.now(UTC) - timedelta(minutes=2)
    for res in db_session.scalars(
        select(InventoryReservation).where(
            InventoryReservation.order_id == order_exp.id
        )
    ).all():
        res.expires_at = order_exp.reservation_expires_at
    db_session.commit()

    # Forbidden for supplier / unrelated buyer
    assert (
        isolated_client.get(
            f"/api/v1/orders/{ctx_exp['order_id']}/payments",
            headers={"Authorization": f"Bearer {other_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.get(
            f"/api/v1/orders/{ctx_exp['order_id']}/payments",
            headers={"Authorization": f"Bearer {ctx_exp['sup_token']}"},
        ).status_code
        == 403
    )

    get_exp = isolated_client.get(
        f"/api/v1/orders/{ctx_exp['order_id']}/payments",
        headers={"Authorization": f"Bearer {ctx_exp['buyer_token']}"},
    )
    assert get_exp.status_code == 200
    exp_json = get_exp.json()
    assert exp_json["order_status"] == "cancelled"
    assert exp_json["payment_status"] == "expired"
    assert exp_json["attempts"][0]["status"] == "expired"
    assert exp_json["attempts"][0]["client_action_payload"] is None
    db_session.expire_all()
    assert db_session.get(Diamond, ctx_exp["diamond_id"]).quantity_reserved == 0

    # Subsequent initiate after expiry returns 409
    assert (
        isolated_client.post(
            f"/api/v1/orders/{ctx_exp['order_id']}/payments/initiate",
            headers={
                "Authorization": f"Bearer {ctx_exp['buyer_token']}",
                "Idempotency-Key": f"pay-postexp-{uuid.uuid4()}",
            },
        ).status_code
        == 409
    )

    # 2. AUTHORIZED attempt is NEVER expired by GET even if reservation_expires_at is in the past
    init_auth = isolated_client.post(
        f"/api/v1/orders/{ctx_auth['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx_auth['buyer_token']}",
            "Idempotency-Key": f"pay-getauth-{uuid.uuid4()}",
        },
    )
    assert init_auth.status_code == 201
    att_auth_data = init_auth.json()

    raw_body, headers = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_auth_get_{uuid.uuid4()}",
            "event_type": "payment.authorized",
            "attempt_id": att_auth_data["id"],
            "provider_order_id": att_auth_data["provider_order_id"],
            "provider_payment_id": "sbx_pay_auth_get_1",
        },
    )
    wh_auth = isolated_client.post(
        "/api/v1/payments/webhooks/sandbox", content=raw_body, headers=headers
    )
    assert wh_auth.status_code == 200

    order_auth = db_session.get(Order, uuid.UUID(ctx_auth["order_id"]))
    order_auth.reservation_expires_at = datetime.now(UTC) - timedelta(minutes=10)
    for res in db_session.scalars(
        select(InventoryReservation).where(
            InventoryReservation.order_id == order_auth.id
        )
    ).all():
        res.expires_at = order_auth.reservation_expires_at
    db_session.commit()

    get_auth = isolated_client.get(
        f"/api/v1/orders/{ctx_auth['order_id']}/payments",
        headers={"Authorization": f"Bearer {ctx_auth['buyer_token']}"},
    )
    assert get_auth.status_code == 200
    auth_json = get_auth.json()
    assert auth_json["order_status"] == "pending_payment"
    assert auth_json["payment_status"] == "authorized"
    assert auth_json["attempts"][0]["status"] == "authorized"
    assert auth_json["attempts"][0]["client_action_payload"] is None
    db_session.expire_all()
    assert db_session.get(Diamond, ctx_auth["diamond_id"]).quantity_reserved == 1


def test_webhook_api_raw_body_hmac_size_limit_pci_and_concurrent_duplicates(
    isolated_client, db_session
):
    """Webhook endpoint enforces 256 KB cap, exact wire-byte HMAC, PCI allowlisting, and concurrent dedup."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(
        isolated_client,
        db_session,
        tag="whapi",
        quantity_available=1,
        order_quantity=1,
    )
    init_res = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"pay-whapi-{uuid.uuid4()}",
        },
    )
    assert init_res.status_code == 201
    att = init_res.json()

    # Unknown provider -> 404
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/razorpay", content=b"{}"
        ).status_code
        == 404
    )

    # Oversized > 256 KB -> 413 without DB writes
    oversized = b"{" + (b" " * (256 * 1024 + 64)) + b"}"
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=oversized
        ).status_code
        == 413
    )

    # Bad signature & tampered raw bytes -> 401 and ZERO persisted events
    payload = {
        "event_id": f"evt_api_cap_{uuid.uuid4()}",
        "event_type": "payment.captured",
        "attempt_id": att["id"],
        "provider_order_id": att["provider_order_id"],
        "provider_payment_id": "sbx_pay_api_cap_1",
        "amount": str(ctx["total_amount"]),
        "currency": ctx["currency"],
        "card_number": "4111111111111111",
        "cvv": "999",
    }
    raw_body, headers = _signed_raw_webhook(provider, payload)
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox",
            content=raw_body,
            headers={"X-Khushi-Signature": "t=1700000000,v1=0000"},
        ).status_code
        == 401
    )
    # Tampered whitespace invalidates raw-byte HMAC
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox",
            content=raw_body + b" ",
            headers=headers,
        ).status_code
        == 401
    )
    assert (
        db_session.scalar(select(func.count()).select_from(PaymentWebhookEvent)) == 0
    )

    # Concurrent identical signed HTTP webhooks serialize safely: 1 processed, 1 duplicate
    barrier = threading.Barrier(2)

    def _post_webhook():
        barrier.wait(timeout=10)
        with TestClient(app) as thread_client:
            return thread_client.post(
                "/api/v1/payments/webhooks/sandbox", content=raw_body, headers=headers
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: _post_webhook(), range(2)))

    assert [r.status_code for r in responses] == [200, 200]
    assert sorted(r.json()["status"] for r in responses) == ["duplicate", "processed"]

    # Same event_id with altered signed body -> 409 digest mismatch
    altered_payload = {**payload, "amount": "1.00"}
    alt_body, alt_headers = _signed_raw_webhook(provider, altered_payload)
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox",
            content=alt_body,
            headers=alt_headers,
        ).status_code
        == 409
    )

    db_session.expire_all()
    diamond = db_session.get(Diamond, ctx["diamond_id"])
    assert diamond.quantity_available == 0
    assert diamond.quantity_reserved == 0
    assert diamond.is_available is False
    assert diamond.listing_status == DiamondListingStatus.PUBLISHED

    stored_ev = db_session.scalar(
        select(PaymentWebhookEvent).where(
            PaymentWebhookEvent.provider_event_id == payload["event_id"]
        )
    )
    assert stored_ev is not None
    assert "card_number" not in json.dumps(stored_ev.sanitized_payload)
    assert "cvv" not in json.dumps(stored_ev.sanitized_payload)


def test_anomaly_mismatch_and_admin_refund_oversight_and_dispatch_apis(
    isolated_client, db_session
):
    """Amount mismatch triggers manual intervention queue, enforces admin RBAC, confirms refund, and audit logs."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="admmismatch")
    init_res = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"pay-mm-api-{uuid.uuid4()}",
        },
    )
    assert init_res.status_code == 201
    att = init_res.json()

    mismatch_amt = ctx["total_amount"] - Decimal("15000.00")
    raw_body, headers = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_mm_api_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": att["id"],
            "provider_order_id": att["provider_order_id"],
            "provider_payment_id": "sbx_pay_mm_api_1",
            "amount": str(mismatch_amt),
            "currency": "USD",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=raw_body, headers=headers
        ).status_code
        == 200
    )

    # Buyer and supplier denied admin payment/refund endpoints -> 403
    for tok in (ctx["buyer_token"], ctx["sup_token"]):
        assert (
            isolated_client.get(
                "/api/v1/admin/payments/refunds",
                headers={"Authorization": f"Bearer {tok}"},
            ).status_code
            == 403
        )
        assert (
            isolated_client.get(
                f"/api/v1/admin/orders/{ctx['order_id']}/payments",
                headers={"Authorization": f"Bearer {tok}"},
            ).status_code
            == 403
        )

    # Admin inspects refund queue
    queue_res = isolated_client.get(
        "/api/v1/admin/payments/refunds",
        params={"status": "requires_manual_intervention"},
        headers={"Authorization": f"Bearer {ctx['admin_token']}"},
    )
    assert queue_res.status_code == 200
    q_data = queue_res.json()
    assert q_data["total"] == 1
    refund_item = q_data["items"][0]
    assert refund_item["order_number"] == ctx["order_number"]
    assert Decimal(refund_item["amount"]) == mismatch_amt
    assert refund_item["currency"] == "USD"
    refund_id = refund_item["id"]

    # Admin order payment detail omits secrets/fingerprints and includes sanitized webhook event
    adm_detail = isolated_client.get(
        f"/api/v1/admin/orders/{ctx['order_id']}/payments",
        headers={"Authorization": f"Bearer {ctx['admin_token']}"},
    )
    assert adm_detail.status_code == 200
    detail_json = adm_detail.json()
    assert detail_json["payment_status"] == "capture_mismatch"
    assert len(detail_json["attempts"]) == 1
    assert "request_fingerprint" not in detail_json["attempts"][0]
    assert len(detail_json["webhook_events"]) == 1

    # Dispatch without confirmation -> 409; extra fields -> 422; non-admin -> 403
    dispatch_url = f"/api/v1/admin/payments/refunds/{refund_id}/dispatch"
    assert (
        isolated_client.post(
            dispatch_url,
            json={"confirm_anomaly_refund": True},
            headers={"Authorization": f"Bearer {ctx['buyer_token']}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.post(
            dispatch_url,
            json={"confirm_anomaly_refund": True, "amount": "1.00"},
            headers={"Authorization": f"Bearer {ctx['admin_token']}"},
        ).status_code
        == 422
    )
    assert (
        isolated_client.post(
            dispatch_url,
            json={"confirm_anomaly_refund": False},
            headers={"Authorization": f"Bearer {ctx['admin_token']}"},
        ).status_code
        == 409
    )

    # Explicit confirmation dispatches refund cleanly and audit-logs anomaly confirmation
    ok_res = isolated_client.post(
        dispatch_url,
        json={"confirm_anomaly_refund": True},
        headers={"Authorization": f"Bearer {ctx['admin_token']}"},
    )
    assert ok_res.status_code == 200
    assert ok_res.json()["status"] == "succeeded"

    db_session.expire_all()
    assert (
        db_session.get(Order, uuid.UUID(ctx["order_id"])).payment_status
        == OrderPaymentStatus.REFUNDED
    )
    claim_audit = db_session.scalar(
        select(AuditLog).where(
            AuditLog.entity_id == uuid.UUID(ctx["order_id"]),
            AuditLog.action == "payment_refund_dispatch_claimed",
        )
    )
    assert claim_audit is not None
    assert claim_audit.details["anomaly_confirmed"] is True


def test_reconcile_api_outside_locks_error_handling_and_production_disabled(
    isolated_client, db_session
):
    """Reconciliation API recovers captured outcomes, handles timeouts with 502, and fails closed in production."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="reconapi")
    init_res = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"pay-reconapi-{uuid.uuid4()}",
        },
    )
    assert init_res.status_code == 201
    att_id = uuid.UUID(init_res.json()["id"])
    prov_order_id = init_res.json()["provider_order_id"]

    recon_url = f"/api/v1/orders/{ctx['order_id']}/payments/reconcile"

    # Extra client fields rejected (422) and supplier denied (403)
    assert (
        isolated_client.post(
            recon_url,
            json={"status": "captured"},
            headers={"Authorization": f"Bearer {ctx['buyer_token']}"},
        ).status_code
        == 422
    )
    assert (
        isolated_client.post(
            recon_url,
            headers={"Authorization": f"Bearer {ctx['sup_token']}"},
        ).status_code
        == 403
    )

    # Provider timeout / unavailable -> 502 without changing attempt to failed or captured
    class _TimeoutProxy:
        def __getattr__(self, name: str):
            return getattr(provider, name)

        @property
        def provider_name(self) -> str:
            return provider.provider_name

        @property
        def is_sandbox(self) -> bool:
            return provider.is_sandbox

        def fetch_payment_status(self, **kwargs):
            raise PaymentProviderError(
                code="gateway_timeout", message="Upstream timeout", retryable=True
            )

    app.dependency_overrides[get_payment_provider] = lambda: _TimeoutProxy()
    assert (
        isolated_client.post(
            recon_url,
            headers={"Authorization": f"Bearer {ctx['buyer_token']}"},
        ).status_code
        == 502
    )
    db_session.expire_all()
    assert (
        db_session.get(PaymentAttempt, att_id).status
        == PaymentAttemptStatus.PENDING_CUSTOMER_ACTION
    )

    # Restore sandbox provider, program captured status, reconcile via API
    app.dependency_overrides[get_payment_provider] = lambda: provider
    provider.set_payment_outcome(
        att_id,
        ProviderPaymentStatusResult(
            provider="sandbox",
            status="captured",
            attempt_id=att_id,
            provider_order_id=prov_order_id,
            provider_payment_id="sbx_pay_recon_api_1",
            captured_amount=ctx["total_amount"],
            captured_currency=ctx["currency"],
            failure_code=None,
            failure_reason=None,
        ),
    )
    rec_res = isolated_client.post(
        recon_url,
        json={"attempt_id": str(att_id)},
        headers={"Authorization": f"Bearer {ctx['buyer_token']}"},
    )
    assert rec_res.status_code == 200
    assert rec_res.json()["order_status"] == "confirmed"
    assert rec_res.json()["payment_status"] == "captured"
    assert rec_res.json()["attempt"]["status"] == "captured"

    # Production settings force DisabledPaymentProvider and return 503 on all payment APIs
    clear_payment_provider_cache()
    prod_settings = Settings(
        _env_file=None,
        APP_ENV="production",
        DATABASE_URL="postgresql+psycopg://diksha6706@127.0.0.1:5432/khushi_marketplace_test",
        CORS_ORIGINS="https://exchange.khushi.in",
        JWT_SECRET_KEY=_sandbox_api_settings().JWT_SECRET_KEY,
        S3_BUCKET_NAME="khushi-prod-private-docs",
    )
    prod_provider = get_payment_provider(settings=prod_settings)
    app.dependency_overrides[get_settings] = lambda: prod_settings
    app.dependency_overrides[get_payment_provider] = lambda: prod_provider

    assert (
        isolated_client.post(
            f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
            headers={
                "Authorization": f"Bearer {ctx['buyer_token']}",
                "Idempotency-Key": f"pay-prod-block-{uuid.uuid4()}",
            },
        ).status_code
        == 503
    )
    assert (
        isolated_client.post(
            recon_url,
            headers={"Authorization": f"Bearer {ctx['admin_token']}"},
        ).status_code
        == 503
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=b"{}"
        ).status_code
        == 503
    )
    assert (
        isolated_client.post(
            f"/api/v1/admin/payments/refunds/{uuid.uuid4()}/dispatch",
            json={"confirm_anomaly_refund": False},
            headers={"Authorization": f"Bearer {ctx['admin_token']}"},
        ).status_code
        == 503
    )



def test_m1_stale_initiated_replay_after_expiry_blocks_provider_and_expires_order(
    isolated_client, db_session
):
    """M1: Replaying an INITIATED attempt after order reservation expiry must NOT call provider and must expire cleanly."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="m1stale")

    create_calls: list[str] = []

    class _CrashAfterPhaseAProxy:
        def __getattr__(self, name: str):
            return getattr(provider, name)

        @property
        def provider_name(self) -> str:
            return provider.provider_name

        @property
        def is_sandbox(self) -> bool:
            return provider.is_sandbox

        def create_payment_intent(self, req):
            create_calls.append(req.idempotency_key)
            raise RuntimeError("Simulated worker crash right after Phase A commit")

    app.dependency_overrides[get_payment_provider] = lambda: _CrashAfterPhaseAProxy()
    idem_key = f"pay-m1-crash-{uuid.uuid4()}"
    crash_res = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": idem_key,
        },
    )
    assert crash_res.status_code == 500
    assert len(create_calls) == 1
    db_session.expire_all()
    att = db_session.scalar(
        select(PaymentAttempt).where(
            PaymentAttempt.order_id == uuid.UUID(ctx["order_id"])
        )
    )
    assert att is not None and att.status == PaymentAttemptStatus.INITIATED

    # Advance past reservation TTL without running manual expiry first
    order_row = db_session.get(Order, uuid.UUID(ctx["order_id"]))
    order_row.reservation_expires_at = datetime.now(UTC) - timedelta(minutes=2)
    for res in db_session.scalars(
        select(InventoryReservation).where(
            InventoryReservation.order_id == order_row.id
        )
    ).all():
        res.expires_at = order_row.reservation_expires_at
    db_session.commit()

    # Replay same Idempotency-Key -> must reject with 409, NEVER call provider again, and expire order cleanly
    create_calls.clear()
    app.dependency_overrides[get_payment_provider] = lambda: _CrashAfterPhaseAProxy()
    replay_res = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": idem_key,
        },
    )
    assert replay_res.status_code == 409
    assert create_calls == []

    db_session.expire_all()
    order_after = db_session.get(Order, uuid.UUID(ctx["order_id"]))
    assert order_after.order_status == OrderStatus.CANCELLED
    assert order_after.payment_status == OrderPaymentStatus.EXPIRED
    assert db_session.get(Diamond, ctx["diamond_id"]).quantity_reserved == 0
    assert (
        db_session.get(PaymentAttempt, att.id).status == PaymentAttemptStatus.EXPIRED
    )


def test_m2_retryable_timeout_preserves_initiated_and_non_retryable_fails_consistently(
    isolated_client, db_session
):
    """M2: Retryable timeout keeps INITIATED (same-key/reconcile works, new key 409); non-retryable marks FAILED."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="m2retry")

    # 1. Retryable timeout AFTER provider already created upstream intent
    class _UpstreamCreatedThenTimeoutProvider:
        def __init__(self, inner: SandboxPaymentProvider) -> None:
            self._inner = inner

        def __getattr__(self, name: str):
            return getattr(self._inner, name)

        @property
        def provider_name(self) -> str:
            return self._inner.provider_name

        @property
        def is_sandbox(self) -> bool:
            return self._inner.is_sandbox

        def create_payment_intent(self, req):
            # Simulate provider succeeding upstream, then network dropping response
            self._inner.create_payment_intent(req)
            raise PaymentProviderError(
                code="gateway_timeout",
                message="Socket read timed out after upstream creation",
                retryable=True,
            )

    app.dependency_overrides[get_payment_provider] = (
        lambda: _UpstreamCreatedThenTimeoutProvider(provider)
    )
    key1 = f"pay-m2-timeout-{uuid.uuid4()}"
    t_res = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": key1,
        },
    )
    assert t_res.status_code == 502

    db_session.expire_all()
    att1 = db_session.scalar(
        select(PaymentAttempt).where(
            PaymentAttempt.order_id == uuid.UUID(ctx["order_id"])
        )
    )
    assert att1 is not None and att1.status == PaymentAttemptStatus.INITIATED

    # Different Idempotency-Key MUST be blocked (409) while Attempt 1 remains unresolved
    app.dependency_overrides[get_payment_provider] = lambda: provider
    other_key_res = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"pay-m2-other-{uuid.uuid4()}",
        },
    )
    assert other_key_res.status_code == 409

    # Retrying exact same key recovers upstream intent idempotently without creating a second attempt
    rec_res = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": key1,
        },
    )
    assert rec_res.status_code == 201
    assert rec_res.json()["id"] == str(att1.id)
    assert rec_res.json()["status"] == "pending_customer_action"

    # 2. Confirmed non-retryable rejection on a fresh order -> marks attempt & order FAILED cleanly
    ctx2 = _setup_order_via_api(isolated_client, db_session, tag="m2nonret")

    class _NonRetryableRejectProvider:
        def __getattr__(self, name: str):
            return getattr(provider, name)

        @property
        def provider_name(self) -> str:
            return provider.provider_name

        @property
        def is_sandbox(self) -> bool:
            return provider.is_sandbox

        def create_payment_intent(self, req):
            raise PaymentProviderError(
                code="merchant_rejected",
                message="Order currency rejected by gateway",
                retryable=False,
            )

    app.dependency_overrides[get_payment_provider] = (
        lambda: _NonRetryableRejectProvider()
    )
    rej_res = isolated_client.post(
        f"/api/v1/orders/{ctx2['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx2['buyer_token']}",
            "Idempotency-Key": f"pay-m2-nonret-{uuid.uuid4()}",
        },
    )
    assert rej_res.status_code == 502

    db_session.expire_all()
    att2 = db_session.scalar(
        select(PaymentAttempt).where(
            PaymentAttempt.order_id == uuid.UUID(ctx2["order_id"])
        )
    )
    assert att2 is not None and att2.status == PaymentAttemptStatus.FAILED
    assert (
        db_session.get(Order, uuid.UUID(ctx2["order_id"])).payment_status
        == OrderPaymentStatus.FAILED
    )

    # Fresh key succeeds cleanly after non-retryable rejection
    app.dependency_overrides[get_payment_provider] = lambda: provider
    fresh_res = isolated_client.post(
        f"/api/v1/orders/{ctx2['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx2['buyer_token']}",
            "Idempotency-Key": f"pay-m2-fresh-{uuid.uuid4()}",
        },
    )
    assert fresh_res.status_code == 201
    assert fresh_res.json()["id"] != str(att2.id)


def test_m3_external_decimal_validation_in_webhook_api_and_capture_service(
    isolated_client, db_session
):
    """M3: NaN, Infinity, negative, zero, >2 decimal scale, and Numeric(14,2) overflow return controlled 422."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="m3dec")
    init_res = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"pay-m3dec-{uuid.uuid4()}",
        },
    )
    assert init_res.status_code == 201
    att = init_res.json()

    invalid_amounts = [
        "NaN",
        "Infinity",
        "-Infinity",
        "-100.00",
        "0.00",
        "0",
        "100.123",
        "1000000000000.00",  # > Numeric(14,2) max 999999999999.99
        True,
    ]
    for bad_amt in invalid_amounts:
        raw_body, headers = _signed_raw_webhook(
            provider,
            {
                "event_id": f"evt_m3_bad_{uuid.uuid4()}",
                "event_type": "payment.captured",
                "attempt_id": att["id"],
                "provider_order_id": att["provider_order_id"],
                "provider_payment_id": "sbx_pay_m3_bad",
                "amount": bad_amt,
                "currency": ctx["currency"],
            },
        )
        res = isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=raw_body, headers=headers
        )
        assert res.status_code == 422, f"Expected 422 for amount={bad_amt!r}, got {res.status_code}"

    # Zero webhook/refund/order mutations occurred
    assert db_session.scalar(select(func.count()).select_from(PaymentWebhookEvent)) == 0
    assert db_session.scalar(select(func.count()).select_from(PaymentRefund)) == 0
    assert (
        db_session.get(Order, uuid.UUID(ctx["order_id"])).payment_status
        == OrderPaymentStatus.PAYMENT_PENDING
    )

    # Direct service-level capture defense rejects non-finite / overflow Decimal before ORM writes
    att_row = db_session.get(PaymentAttempt, uuid.UUID(att["id"]))
    order_row = db_session.get(Order, uuid.UUID(ctx["order_id"]))
    for bad_dec in (Decimal("NaN"), Decimal("Infinity"), Decimal("-5.00"), Decimal("1000000000000.00")):
        with pytest.raises(HTTPException) as exc:
            _apply_verified_capture_under_canonical_locks(
                db_session,
                locked_diamonds={},
                locked_order=order_row,
                locked_subs=[],
                locked_reservations=[],
                locked_attempts=[att_row],
                locked_refunds=[],
                target_attempt=att_row,
                provider_order_id=att["provider_order_id"],
                provider_payment_id="sbx_pay_m3_srv",
                captured_amount=bad_dec,
                captured_currency="INR",
                actor_user_id=None,
                ip_address=None,
            )
        assert exc.value.status_code == 422


def test_m4_rejected_webhooks_checkout_zero_db_pool_connections(isolated_client):
    """M4 instrumentation: 404 provider, 413 oversized body, 401 HMAC rejection, and 503 disabled check out 0 DB connections."""
    _use_sandbox_provider()
    checkouts: list[str] = []

    def _on_checkout(dbapi_conn, conn_record, conn_proxy):
        checkouts.append("checkout")

    event.listen(test_engine, "checkout", _on_checkout)
    try:
        checks = [
            lambda: isolated_client.post(
                "/api/v1/payments/webhooks/unknown", content=b"{}"
            ),
            lambda: isolated_client.post(
                "/api/v1/payments/webhooks/sandbox",
                content=b"{" + (b" " * (256 * 1024 + 32)) + b"}",
            ),
            lambda: isolated_client.post(
                "/api/v1/payments/webhooks/sandbox",
                content=b'{"event_id":"e_m4","event_type":"payment.captured"}',
                headers={"X-Khushi-Signature": "t=1700000000,v1=bad"},
            ),
        ]
        for fn in checks:
            checkouts.clear()
            r = fn()
            assert r.status_code in (401, 404, 413)
            assert checkouts == []

        # Production disabled 503 also performs 0 DB checkouts
        clear_payment_provider_cache()
        prod_settings = Settings(
            _env_file=None,
            APP_ENV="production",
            DATABASE_URL="postgresql+psycopg://diksha6706@127.0.0.1:5432/khushi_marketplace_test",
            CORS_ORIGINS="https://exchange.khushi.in",
            JWT_SECRET_KEY=_sandbox_api_settings().JWT_SECRET_KEY,
            S3_BUCKET_NAME="khushi-prod-private-docs",
        )
        prod_provider = get_payment_provider(settings=prod_settings)
        app.dependency_overrides[get_settings] = lambda: prod_settings
        app.dependency_overrides[get_payment_provider] = lambda: prod_provider
        checkouts.clear()
        r_prod = isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=b"{}"
        )
        assert r_prod.status_code == 503
        assert checkouts == []
    finally:
        event.remove(test_engine, "checkout", _on_checkout)


def test_l1_idempotent_replay_and_service_noop_release_locks_on_reused_session(
    isolated_client, db_session
):
    """L1: Idempotent initiate replay commits/releases FOR UPDATE row locks immediately on reused sessions."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="l1lock")
    buyer_user = db_session.get(
        __import__("app.models.user", fromlist=["User"]).User,
        uuid.UUID(ctx["buyer_user_id"]),
    )
    settings = _sandbox_api_settings()
    idem_key = f"pay-l1-{uuid.uuid4()}"

    att1, created1 = initiate_order_payment(
        db_session,
        order_id=uuid.UUID(ctx["order_id"]),
        buyer_user=buyer_user,
        raw_idempotency_key=idem_key,
        provider=provider,
        settings=settings,
    )
    assert created1 is True

    att2, created2 = initiate_order_payment(
        db_session,
        order_id=uuid.UUID(ctx["order_id"]),
        buyer_user=buyer_user,
        raw_idempotency_key=idem_key,
        provider=provider,
        settings=settings,
    )
    assert created2 is False
    assert att2.id == att1.id

    # Verify DB session does not remain in an uncommitted lock-holding transaction after replay
    assert db_session.in_transaction() is False


def test_http_api_concurrent_initiation_idempotency_and_distinct_key_conflict(
    isolated_client, db_session
):
    """HTTP concurrency: identical concurrent initiations return 201+200 (1 row); distinct keys yield 201+409."""
    _use_sandbox_provider()
    ctx_same = _setup_order_via_api(isolated_client, db_session, tag="conc_same")
    ctx_diff = _setup_order_via_api(isolated_client, db_session, tag="conc_diff")

    # 1. Identical Idempotency-Key concurrency over HTTP
    same_key = f"pay-conc-same-{uuid.uuid4()}"
    b1 = threading.Barrier(2)

    def _call_same():
        b1.wait(timeout=10)
        with TestClient(app) as tc:
            return tc.post(
                f"/api/v1/orders/{ctx_same['order_id']}/payments/initiate",
                headers={
                    "Authorization": f"Bearer {ctx_same['buyer_token']}",
                    "Idempotency-Key": same_key,
                },
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        same_res = list(pool.map(lambda _: _call_same(), range(2)))

    assert sorted(r.status_code for r in same_res) == [200, 201]
    assert same_res[0].json()["id"] == same_res[1].json()["id"]
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(PaymentAttempt)
            .where(PaymentAttempt.order_id == uuid.UUID(ctx_same["order_id"]))
        )
        == 1
    )

    # 2. Distinct Idempotency-Keys racing on the same order -> 201 + 409 (1 row)
    b2 = threading.Barrier(2)

    def _call_diff(idx: int):
        b2.wait(timeout=10)
        with TestClient(app) as tc:
            return tc.post(
                f"/api/v1/orders/{ctx_diff['order_id']}/payments/initiate",
                headers={
                    "Authorization": f"Bearer {ctx_diff['buyer_token']}",
                    "Idempotency-Key": f"pay-conc-diff-{idx}-{uuid.uuid4()}",
                },
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        diff_res = list(pool.map(_call_diff, range(2)))

    assert sorted(r.status_code for r in diff_res) == [201, 409]
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(PaymentAttempt)
            .where(PaymentAttempt.order_id == uuid.UUID(ctx_diff["order_id"]))
        )
        == 1
    )


def test_http_api_b2b_membership_suspension_and_unapproved_org_blocking(
    isolated_client, db_session
):
    """B2B member loses payment API access cleanly when membership is suspended or org unapproved."""
    _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="b2bsec", b2b=False)
    owner_token, owner_dict = _register_and_login(
        isolated_client, email="b2b_owner_sec@khushi.in"
    )
    member_token, member_dict = _register_and_login(
        isolated_client, email="b2b_member_sec@khushi.in"
    )

    org = _create_b2b_buyer_org(
        db_session,
        owner_user_id=uuid.UUID(owner_dict["id"]),
        legal_name="B2B Security Test Jewellers Pvt Ltd",
        onboarding_status=OnboardingStatus.APPROVED,
        extra_buyer_user_id=uuid.UUID(member_dict["id"]),
    )

    # Reuse diamond created in ctx to place an order owned by the approved B2B org
    ord_res = isolated_client.post(
        "/api/v1/orders",
        json={
            "buyer_business_id": str(org.id),
            "items": [
                {
                    "source_type": "catalogue",
                    "diamond_id": str(ctx["diamond_id"]),
                    "quantity": 1,
                }
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {owner_token}",
            "Idempotency-Key": f"ord-b2bsec-{uuid.uuid4()}",
        },
    )
    assert ord_res.status_code == 201, ord_res.text
    b2b_order_id = ord_res.json()["id"]

    # Active approved B2B member can GET and initiate/reconcile
    assert (
        isolated_client.get(
            f"/api/v1/orders/{b2b_order_id}/payments",
            headers={"Authorization": f"Bearer {member_token}"},
        ).status_code
        == 200
    )
    init_m = isolated_client.post(
        f"/api/v1/orders/{b2b_order_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {member_token}",
            "Idempotency-Key": f"pay-b2b-mem-{uuid.uuid4()}",
        },
    )
    assert init_m.status_code == 201

    # Suspend member's business membership -> immediate 403 across initiate, GET, reconcile
    mem_row = db_session.scalar(
        select(BusinessMembership).where(
            BusinessMembership.business_account_id == org.id,
            BusinessMembership.user_id == uuid.UUID(member_dict["id"]),
        )
    )
    assert mem_row is not None
    mem_row.status = MembershipStatus.SUSPENDED
    db_session.commit()

    for call in (
        lambda: isolated_client.post(
            f"/api/v1/orders/{b2b_order_id}/payments/initiate",
            headers={
                "Authorization": f"Bearer {member_token}",
                "Idempotency-Key": f"pay-b2b-susp-{uuid.uuid4()}",
            },
        ),
        lambda: isolated_client.get(
            f"/api/v1/orders/{b2b_order_id}/payments",
            headers={"Authorization": f"Bearer {member_token}"},
        ),
        lambda: isolated_client.post(
            f"/api/v1/orders/{b2b_order_id}/payments/reconcile",
            headers={"Authorization": f"Bearer {member_token}"},
        ),
    ):
        assert call().status_code == 403

    # Also test unapproved B2B org blocks even owner from reading/reconciling
    biz_row = db_session.get(BusinessAccount, org.id)
    biz_row.onboarding_status = OnboardingStatus.SUBMITTED
    db_session.commit()
    assert (
        isolated_client.get(
            f"/api/v1/orders/{b2b_order_id}/payments",
            headers={"Authorization": f"Bearer {owner_token}"},
        ).status_code
        == 403
    )


def test_http_webhook_edge_events_replay_window_refund_events_and_late_capture(
    isolated_client, db_session
):
    """HTTP webhook covers stale/future timestamps (401), ignored/unmatched (200), late capture + refund events."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="whedges")
    init_res = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"pay-whedges-{uuid.uuid4()}",
        },
    )
    assert init_res.status_code == 201
    att = init_res.json()

    now_ts = int(datetime.now(UTC).timestamp())
    sample_body = json.dumps(
        {
            "event_id": f"evt_ts_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": att["id"],
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
        separators=(",", ":"),
    ).encode("utf-8")

    # 1. Stale timestamp (> 300s) & far-future timestamp (> +300s) -> 401
    for bad_ts in (now_ts - 400, now_ts + 400):
        bad_headers = provider.sign_webhook_payload(sample_body, timestamp=bad_ts)
        assert (
            isolated_client.post(
                "/api/v1/payments/webhooks/sandbox",
                content=sample_body,
                headers=bad_headers,
            ).status_code
            == 401
        )

    # 2. Unsupported event -> 200 status="ignored"
    ign_body, ign_headers = _signed_raw_webhook(
        provider,
        {"event_id": f"evt_ign_http_{uuid.uuid4()}", "event_type": "charge.dispute.updated"},
    )
    ign_res = isolated_client.post(
        "/api/v1/payments/webhooks/sandbox", content=ign_body, headers=ign_headers
    )
    assert ign_res.status_code == 200
    assert ign_res.json()["status"] == "ignored"

    # 3. Unmatched target -> 200 status="unmatched"
    unm_body, unm_headers = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_unm_http_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": str(uuid.uuid4()),
            "provider_order_id": "sbx_ord_nonexistent_http",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )
    unm_res = isolated_client.post(
        "/api/v1/payments/webhooks/sandbox", content=unm_body, headers=unm_headers
    )
    assert unm_res.status_code == 200
    assert unm_res.json()["status"] == "unmatched"

    # 4. Expire order, then deliver late capture HTTP webhook -> automatic refund SUCCEEDED
    order_row = db_session.get(Order, uuid.UUID(ctx["order_id"]))
    order_row.reservation_expires_at = datetime.now(UTC) - timedelta(minutes=3)
    for res in db_session.scalars(
        select(InventoryReservation).where(
            InventoryReservation.order_id == order_row.id
        )
    ).all():
        res.expires_at = order_row.reservation_expires_at
    db_session.commit()
    assert expire_stale_order_reservations(db_session, order_ids=[order_row.id]) == 1

    late_body, late_headers = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_late_http_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": att["id"],
            "provider_order_id": att["provider_order_id"],
            "provider_payment_id": "sbx_pay_late_http_1",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )
    late_res = isolated_client.post(
        "/api/v1/payments/webhooks/sandbox", content=late_body, headers=late_headers
    )
    assert late_res.status_code == 200
    assert late_res.json()["status"] == "processed"

    get_after_late = isolated_client.get(
        f"/api/v1/orders/{ctx['order_id']}/payments",
        headers={"Authorization": f"Bearer {ctx['buyer_token']}"},
    )
    assert get_after_late.status_code == 200
    assert get_after_late.json()["payment_status"] == "refunded"
    assert get_after_late.json()["refunds"][0]["status"] == "succeeded"
    db_session.expire_all()
    assert db_session.get(Diamond, ctx["diamond_id"]).quantity_available == 2

    # 5. Also verify refund.failed & refund.processed webhook endpoints on a fresh mismatch refund
    ctx2 = _setup_order_via_api(isolated_client, db_session, tag="whrefevt")
    init2 = isolated_client.post(
        f"/api/v1/orders/{ctx2['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx2['buyer_token']}",
            "Idempotency-Key": f"pay-whref-{uuid.uuid4()}",
        },
    ).json()
    mm_body, mm_headers = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_mm_wh_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init2["id"],
            "provider_order_id": init2["provider_order_id"],
            "provider_payment_id": "sbx_pay_whref_1",
            "amount": str(ctx2["total_amount"] - Decimal("100.00")),
            "currency": ctx2["currency"],
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=mm_body, headers=mm_headers
        ).status_code
        == 200
    )
    ref_fail_body, ref_fail_headers = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_ref_fail_{uuid.uuid4()}",
            "event_type": "refund.failed",
            "attempt_id": init2["id"],
            "provider_refund_id": "sbx_ref_wh_1",
            "failure_reason": "Gateway bank failure",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox",
            content=ref_fail_body,
            headers=ref_fail_headers,
        ).status_code
        == 200
    )
    db_session.expire_all()
    refund2 = db_session.scalar(
        select(PaymentRefund).where(PaymentRefund.order_id == uuid.UUID(ctx2["order_id"]))
    )
    assert refund2 is not None and refund2.status == PaymentRefundStatus.FAILED

    ref_ok_body, ref_ok_headers = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_ref_ok_{uuid.uuid4()}",
            "event_type": "refund.processed",
            "attempt_id": init2["id"],
            "provider_refund_id": "sbx_ref_wh_1",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox",
            content=ref_ok_body,
            headers=ref_ok_headers,
        ).status_code
        == 200
    )
    db_session.expire_all()
    assert db_session.get(PaymentRefund, refund2.id).status == PaymentRefundStatus.SUCCEEDED
    assert (
        db_session.get(Order, uuid.UUID(ctx2["order_id"])).payment_status
        == OrderPaymentStatus.REFUNDED
    )


def test_http_admin_refund_timeout_retry_recovery_and_lease_conflict(
    isolated_client, db_session
):
    """Admin refund dispatch handles timeout -> FAILED -> HTTP retry SUCCEEDED and enforces active lease 409."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="admretry")
    att = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"pay-admretry-{uuid.uuid4()}",
        },
    ).json()

    mm_amt = ctx["total_amount"] - Decimal("500.00")
    mm_body, mm_headers = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_admret_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": att["id"],
            "provider_order_id": att["provider_order_id"],
            "provider_payment_id": "sbx_pay_admret_1",
            "amount": str(mm_amt),
            "currency": ctx["currency"],
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=mm_body, headers=mm_headers
        ).status_code
        == 200
    )

    refund = db_session.scalar(
        select(PaymentRefund).where(PaymentRefund.order_id == uuid.UUID(ctx["order_id"]))
    )
    assert refund is not None
    provider.set_refund_outcome(
        refund.idempotency_key,
        PaymentProviderError(
            code="refund_timeout", message="Refund timeout", retryable=True
        ),
    )

    # First admin dispatch hits simulated provider timeout -> returns 200 with status=failed
    r1 = isolated_client.post(
        f"/api/v1/admin/payments/refunds/{refund.id}/dispatch",
        json={"confirm_anomaly_refund": True},
        headers={"Authorization": f"Bearer {ctx['admin_token']}"},
    )
    assert r1.status_code == 200
    assert r1.json()["status"] == "failed"
    assert r1.json()["attempt_count"] == 1

    # Simulated active worker lease -> concurrent admin dispatch returns 409
    db_session.expire_all()
    refund_row = db_session.get(PaymentRefund, refund.id)
    refund_row.status = PaymentRefundStatus.PROCESSING
    refund_row.last_dispatched_at = datetime.now(UTC)
    db_session.commit()

    r_lease = isolated_client.post(
        f"/api/v1/admin/payments/refunds/{refund.id}/dispatch",
        json={"confirm_anomaly_refund": True},
        headers={"Authorization": f"Bearer {ctx['admin_token']}"},
    )
    assert r_lease.status_code == 409

    # Clear active lease -> retry recovers cleanly to SUCCEEDED
    refund_row.status = PaymentRefundStatus.FAILED
    refund_row.last_dispatched_at = None
    db_session.commit()

    r2 = isolated_client.post(
        f"/api/v1/admin/payments/refunds/{refund.id}/dispatch",
        json={"confirm_anomaly_refund": True},
        headers={"Authorization": f"Bearer {ctx['admin_token']}"},
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "succeeded"


def test_http_concurrent_cancel_vs_capture_webhook_race(
    isolated_client, db_session
):
    """Concurrent HTTP POST /orders/{id}/cancel vs POST /payments/webhooks/sandbox serializes stock cleanly."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(
        isolated_client,
        db_session,
        tag="httprace",
        quantity_available=3,
        order_quantity=1,
    )
    att = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"pay-httprace-{uuid.uuid4()}",
        },
    ).json()
    raw_body, headers = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_httprace_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": att["id"],
            "provider_order_id": att["provider_order_id"],
            "provider_payment_id": "sbx_pay_httprace_1",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )

    barrier = threading.Barrier(2)

    def _http_cancel():
        barrier.wait(timeout=10)
        with TestClient(app) as tc:
            return tc.post(
                f"/api/v1/orders/{ctx['order_id']}/cancel",
                json={"reason": "Concurrent HTTP buyer cancellation"},
                headers={"Authorization": f"Bearer {ctx['buyer_token']}"},
            )

    def _http_webhook():
        barrier.wait(timeout=10)
        with TestClient(app) as tc:
            return tc.post(
                "/api/v1/payments/webhooks/sandbox",
                content=raw_body,
                headers=headers,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        c_fut = pool.submit(_http_cancel)
        w_fut = pool.submit(_http_webhook)
        c_res = c_fut.result()
        w_res = w_fut.result()

    assert w_res.status_code == 200
    assert w_res.json()["status"] == "processed"

    db_session.expire_all()
    diamond = db_session.get(Diamond, ctx["diamond_id"])
    order_row = db_session.get(Order, uuid.UUID(ctx["order_id"]))

    if c_res.status_code == 200:
        assert diamond.quantity_available == 3
        assert diamond.quantity_reserved == 0
        assert order_row.order_status == OrderStatus.CANCELLED
        assert order_row.payment_status == OrderPaymentStatus.REFUNDED
    else:
        assert c_res.status_code == 409
        assert diamond.quantity_available == 2
        assert diamond.quantity_reserved == 0
        assert order_row.order_status == OrderStatus.CONFIRMED
        assert order_row.payment_status == OrderPaymentStatus.CAPTURED
