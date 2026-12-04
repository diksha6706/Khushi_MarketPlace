"""Stage 5.2.3 Financial Ledger, Commissions, Settlements, Fulfilment, Notifications, Razorpay & Security Tests."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import threading
import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.config import Settings
from app.core.email import DevMemoryEmailProvider, DisabledEmailProvider, clear_email_provider_cache
from app.core.payments import (
    PaymentIntentRequest,
    PaymentProviderDisabledError,
    RazorpayPaymentProvider,
    RefundCreateRequest,
    WebhookSignatureError,
    clear_payment_provider_cache,
    get_payment_provider,
)
from app.core.rate_limit import rate_limiter
from app.core.storage import NoopMalwareScanner, sweep_orphan_storage_keys
from app.models.finance import (
    CommissionScope,
    LedgerAccountType,
    LedgerEntry,
    LedgerEntrySide,
    LedgerTransaction,
    LedgerTransactionType,
    SettlementStatus,
)
from app.models.notification import EmailDeliveryLog, EmailDeliveryStatus, Notification
from app.models.order import (
    Order,
    OrderItem,
    OrderPaymentStatus,
    OrderStatus,
    SupplierFulfilmentStatus,
    SupplierOrder,
)
from app.models.payment import PaymentAttempt, PaymentRefund, PaymentRefundStatus
from app.models.supplier import SupplierProfile
from app.services import finance_service, notification_service
from tests.conftest import TestSessionLocal
from tests.test_enquiries_stage_5_1 import _create_published_diamond
from tests.test_orders_stage_5_2_1 import _shipping_payload
from tests.test_payment_api_stage_5_2_2_step4 import (
    _setup_order_via_api,
    _signed_raw_webhook,
    _use_sandbox_provider,
)
from tests.test_security_phase_d import (
    _create_admin_token,
    _register_and_login,
    _setup_approved_supplier,
)


def test_ledger_immutability_and_balance_trigger_enforced_at_postgres_level(
    isolated_client, db_session
):
    """DB triggers block unbalanced ledger transactions and any UPDATE/DELETE on posted ledger history."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="f3trigg")
    order_id = uuid.UUID(ctx["order_id"])

    init = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"s523-init-{uuid.uuid4()}",
        },
    ).json()
    cap_raw, cap_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_s523_trigg_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init["id"],
            "provider_order_id": init["provider_order_id"],
            "provider_payment_id": "sbx_pay_s523_1",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=cap_raw, headers=cap_hdr
        ).json()["status"]
        == "processed"
    )

    db_session.expire_all()
    tx = db_session.scalar(
        select(LedgerTransaction).where(
            LedgerTransaction.reference_id == uuid.UUID(init["id"])
        )
    )
    assert tx is not None
    entries = list(
        db_session.scalars(
            select(LedgerEntry).where(LedgerEntry.ledger_transaction_id == tx.id)
        ).all()
    )
    assert len(entries) == 3  # Cash DR, Commission CR, Supplier Payable CR
    debits = sum(e.amount for e in entries if e.entry_side == LedgerEntrySide.DEBIT)
    credits = sum(e.amount for e in entries if e.entry_side == LedgerEntrySide.CREDIT)
    assert debits == credits == ctx["total_amount"]

    # PostgreSQL trigger rejects UPDATE/DELETE on posted entries & transactions
    with pytest.raises(DBAPIError):
        db_session.execute(
            text("UPDATE ledger_entries SET amount = 1.00 WHERE id = :id"),
            {"id": str(entries[0].id)},
        )
    db_session.rollback()

    with pytest.raises(DBAPIError):
        db_session.execute(
            text("DELETE FROM ledger_transactions WHERE id = :id"),
            {"id": str(tx.id)},
        )
    db_session.rollback()

    # Unbalanced double-entry transaction fails DEFERRABLE trigger on COMMIT
    cash_acc = finance_service.get_platform_account(
        db_session,
        account_type=LedgerAccountType.ASSET_CASH_CLEARING,
        currency="INR",
    )
    bad_tx = LedgerTransaction(
        id=uuid.uuid4(),
        transaction_type=LedgerTransactionType.MANUAL_ADJUSTMENT,
        reference_type="test",
        reference_id=uuid.uuid4(),
        idempotency_key=f"bad-unbal-{uuid.uuid4()}",
        currency="INR",
        description="Unbalanced test",
    )
    db_session.add(bad_tx)
    db_session.flush()
    db_session.add(
        LedgerEntry(
            id=uuid.uuid4(),
            ledger_transaction_id=bad_tx.id,
            ledger_account_id=cash_acc.id,
            entry_side=LedgerEntrySide.DEBIT,
            amount=Decimal("100.00"),
            currency="INR",
        )
    )
    with pytest.raises(DBAPIError):
        db_session.commit()
    db_session.rollback()


def test_commission_config_snapshots_preserve_history_across_rate_changes(
    isolated_client, db_session
):
    """Supplier-specific & platform commission changes apply only to new orders, never altering past snapshots."""
    _use_sandbox_provider()
    admin_token = _create_admin_token(
        isolated_client, db_session, email="comm_adm@khushi.in"
    )
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="comm_sup@khushi.in",
        legal_name="Commission Atelier",
        display_name="Commission Atelier",
        admin_token=admin_token,
    )
    diamond_id = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        admin_token=admin_token,
        sku="COMM-TEST-01",
        carat="2.000",
        price_per_carat="100000.0000",
        quantity_available=5,
    )
    buyer_token, _ = _register_and_login(
        isolated_client, email="comm_buyer@khushi.in", role="customer"
    )
    sp = db_session.scalar(
        select(SupplierProfile).where(SupplierProfile.business_account_id == uuid.UUID(biz_id))
    )

    # Order 1 uses default 2.5%
    ord1 = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [{"source_type": "catalogue", "diamond_id": diamond_id, "quantity": 1}],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": f"comm-ord1-{uuid.uuid4()}",
        },
    ).json()
    sub1 = db_session.scalar(
        select(SupplierOrder).where(SupplierOrder.order_id == uuid.UUID(ord1["id"]))
    )
    item1 = db_session.scalar(
        select(OrderItem).where(OrderItem.order_id == uuid.UUID(ord1["id"]))
    )
    assert sub1.commission_rate == Decimal("0.0250")
    assert sub1.commission_amount == Decimal("5000.00")
    assert item1.commission_rate == Decimal("0.0250")
    assert item1.commission_amount == Decimal("5000.00")
    assert item1.supplier_net_amount == Decimal("195000.00")

    # Admin configures 5% supplier override
    cfg_res = isolated_client.post(
        "/api/v1/admin/finance/commissions",
        json={
            "scope": "supplier_override",
            "supplier_profile_id": str(sp.id),
            "commission_rate": "0.0500",
            "notes": "Bespoke tier rate",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert cfg_res.status_code == 201
    assert Decimal(cfg_res.json()["commission_rate"]) == Decimal("0.0500")

    # Order 2 uses new 5% while Order 1 remains untouched at 2.5%
    ord2 = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [{"source_type": "catalogue", "diamond_id": diamond_id, "quantity": 1}],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": f"comm-ord2-{uuid.uuid4()}",
        },
    ).json()
    db_session.expire_all()
    sub1_after = db_session.get(SupplierOrder, sub1.id)
    sub2 = db_session.scalar(
        select(SupplierOrder).where(SupplierOrder.order_id == uuid.UUID(ord2["id"]))
    )
    assert sub1_after.commission_rate == Decimal("0.0250")
    assert sub1_after.commission_amount == Decimal("5000.00")
    assert sub2.commission_rate == Decimal("0.0500")
    assert sub2.commission_amount == Decimal("10000.00")
    assert sub2.supplier_net_amount == Decimal("190000.00")


def test_supplier_fulfilment_settlement_partial_retry_and_concurrency(
    isolated_client, db_session
):
    """Full capture -> supplier fulfilment -> partial settlement -> fail/retry -> concurrent over-settlement protection -> balanced ledger."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="s523full")
    order_id = uuid.UUID(ctx["order_id"])
    admin_hdr = {"Authorization": f"Bearer {ctx['admin_token']}"}
    sup_hdr = {"Authorization": f"Bearer {ctx['sup_token']}"}

    sub_order = db_session.scalar(
        select(SupplierOrder).where(SupplierOrder.order_id == order_id)
    )
    sp = db_session.get(SupplierProfile, sub_order.supplier_profile_id)
    biz_id = str(sp.business_account_id)

    # Cannot fulfil unpaid sub-order
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/orders/{sub_order.id}/fulfilment",
            json={"target_status": "confirmed"},
            headers=sup_hdr,
        ).status_code
        == 409
    )

    # Capture order
    init = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"set-init-{uuid.uuid4()}",
        },
    ).json()
    cap_raw, cap_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_set_cap_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init["id"],
            "provider_order_id": init["provider_order_id"],
            "provider_payment_id": "sbx_pay_set_1",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=cap_raw, headers=cap_hdr
        ).json()["status"]
        == "processed"
    )

    # Cannot settle before delivery
    assert (
        isolated_client.post(
            "/api/v1/admin/finance/settlements",
            json={
                "supplier_profile_id": str(sp.id),
                "currency": "INR",
                "allocations": [{"supplier_order_id": str(sub_order.id)}],
            },
            headers={**admin_hdr, "Idempotency-Key": f"set-early-{uuid.uuid4()}"},
        ).status_code
        == 409
    )

    # Tenant isolation: another supplier gets 403
    other_sup_token, _, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="other_set_sup@khushi.in",
        legal_name="Other House",
        display_name="Other House",
        admin_token=ctx["admin_token"],
    )
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/businesses/{biz_id}/orders",
            headers={"Authorization": f"Bearer {other_sup_token}"},
        ).status_code
        == 403
    )

    # Supplier advances: confirmed -> packed -> shipped (requires tracking) -> delivered
    for st in ["confirmed", "packed"]:
        r = isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/orders/{sub_order.id}/fulfilment",
            json={"target_status": st},
            headers=sup_hdr,
        )
        assert r.status_code == 200
        assert r.json()["fulfilment_status"] == st

    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/orders/{sub_order.id}/fulfilment",
            json={"target_status": "shipped"},
            headers=sup_hdr,
        ).status_code
        == 422
    )
    r_ship = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/orders/{sub_order.id}/fulfilment",
        json={
            "target_status": "shipped",
            "carrier_name": "Malca-Amit Armored",
            "tracking_number": "MA-IN-998877",
        },
        headers=sup_hdr,
    )
    assert r_ship.status_code == 200 and r_ship.json()["fulfilment_status"] == "shipped"

    r_del = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/orders/{sub_order.id}/fulfilment",
        json={"target_status": "delivered"},
        headers=sup_hdr,
    )
    assert r_del.status_code == 200
    assert r_del.json()["order_status"] == "fulfilled"

    # Check supplier earnings summary
    earn = isolated_client.get(
        f"/api/v1/suppliers/businesses/{biz_id}/earnings", headers=sup_hdr
    ).json()
    net_amt = Decimal(earn["eligible_for_settlement_amount"])
    assert net_amt == sub_order.supplier_net_amount
    assert net_amt == Decimal("243750.00")

    # Partial settlement #1: 100,000.00
    b1_key = f"set-b1-{uuid.uuid4()}"
    b1_res = isolated_client.post(
        "/api/v1/admin/finance/settlements",
        json={
            "supplier_profile_id": str(sp.id),
            "currency": "INR",
            "allocations": [
                {"supplier_order_id": str(sub_order.id), "amount": "100000.00"}
            ],
        },
        headers={**admin_hdr, "Idempotency-Key": b1_key},
    )
    assert b1_res.status_code == 201
    b1_id = b1_res.json()["id"]

    # Idempotent replay returns 200
    assert (
        isolated_client.post(
            "/api/v1/admin/finance/settlements",
            json={
                "supplier_profile_id": str(sp.id),
                "currency": "INR",
                "allocations": [
                    {"supplier_order_id": str(sub_order.id), "amount": "100000.00"}
                ],
            },
            headers={**admin_hdr, "Idempotency-Key": b1_key},
        ).status_code
        == 200
    )

    # Approve -> simulate failure -> retry succeed -> idempotent repeat
    assert (
        isolated_client.post(
            f"/api/v1/admin/finance/settlements/{b1_id}/approve", headers=admin_hdr
        ).json()["status"]
        == "approved"
    )
    assert (
        isolated_client.post(
            f"/api/v1/admin/finance/settlements/{b1_id}/process",
            json={"simulate_failure": True, "failure_reason": "NEFT timeout"},
            headers=admin_hdr,
        ).json()["status"]
        == "failed"
    )
    proc_ok = isolated_client.post(
        f"/api/v1/admin/finance/settlements/{b1_id}/process",
        json={"payout_reference": "UTR-KHUSHI-001"},
        headers=admin_hdr,
    )
    assert proc_ok.status_code == 200 and proc_ok.json()["status"] == "settled"
    # Idempotent repeat does not fail or double post
    assert (
        isolated_client.post(
            f"/api/v1/admin/finance/settlements/{b1_id}/process",
            json={"payout_reference": "UTR-KHUSHI-001"},
            headers=admin_hdr,
        ).json()["status"]
        == "settled"
    )

    # Concurrent settlement creation racing for the remaining 143,750.00: exactly 1 succeeds, 1 gets 409!
    from app.models.user import User
    from app.schemas.finance import SettlementBatchCreateRequest

    admin_user = db_session.scalar(
        select(User).where(User.email == f"adm_{'s523full'}@khushi.in")
    )
    barrier = threading.Barrier(2)

    def _race_settle(tag_k: str):
        with TestSessionLocal() as s:
            u = s.get(User, admin_user.id)
            barrier.wait(timeout=10)
            try:
                finance_service.create_settlement_batch(
                    s,
                    admin_user=u,
                    payload=SettlementBatchCreateRequest(
                        supplier_profile_id=sp.id,
                        currency="INR",
                        allocations=[
                            {
                                "supplier_order_id": sub_order.id,
                                "amount": Decimal("143750.00"),
                            }
                        ],
                    ),
                    raw_idempotency_key=f"race-b2-{tag_k}-{uuid.uuid4()}",
                )
                return "ok"
            except Exception as exc:
                return getattr(exc, "status_code", 500)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [f.result() for f in [pool.submit(_race_settle, "1"), pool.submit(_race_settle, "2")]]
    assert sorted(str(x) for x in outcomes) == ["409", "ok"]

    # Reconciliation & metrics report balanced ledger
    rec = isolated_client.get(
        "/api/v1/admin/finance/reconciliation", headers=admin_hdr
    ).json()
    assert rec["is_balanced"] is True
    assert Decimal(rec["total_ledger_debits"]) == Decimal(rec["total_ledger_credits"])
    metrics_res = isolated_client.get("/api/v1/admin/metrics", headers=admin_hdr)
    assert metrics_res.status_code == 200, metrics_res.text
    metrics = metrics_res.json()
    assert metrics["orders_total"] == 1
    assert Decimal(metrics["total_commission_recognized_inr"]) == Decimal("6250.00")

    # Admin orders, audit logs & ledger transactions oversight endpoints
    ord_list_res = isolated_client.get("/api/v1/admin/orders", headers=admin_hdr)
    assert ord_list_res.status_code == 200 and ord_list_res.json()["total"] == 1
    ord_det_res = isolated_client.get(f"/api/v1/admin/orders/{order_id}", headers=admin_hdr)
    assert ord_det_res.status_code == 200 and ord_det_res.json()["order_number"] == ctx["order_number"]
    audit_res = isolated_client.get("/api/v1/admin/audit-logs", headers=admin_hdr)
    assert audit_res.status_code == 200 and audit_res.json()["total"] >= 1
    ledger_res = isolated_client.get("/api/v1/admin/finance/ledger/transactions", headers=admin_hdr)
    assert ledger_res.status_code == 200 and ledger_res.json()["total"] >= 2


def test_refund_reverses_supplier_payable_and_commission_in_ledger(
    isolated_client, db_session
):
    """Refunding a confirmed captured order posts balanced REFUND_REVERSAL removing settleable payable."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="s523refrev")
    order_id = uuid.UUID(ctx["order_id"])
    admin_hdr = {"Authorization": f"Bearer {ctx['admin_token']}"}

    init = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"rev-init-{uuid.uuid4()}",
        },
    ).json()
    cap_raw, cap_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_rev_cap_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init["id"],
            "provider_order_id": init["provider_order_id"],
            "provider_payment_id": "sbx_pay_rev_1",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=cap_raw, headers=cap_hdr
        ).json()["status"]
        == "processed"
    )

    sub_order = db_session.scalar(
        select(SupplierOrder).where(SupplierOrder.order_id == order_id)
    )
    sp = db_session.get(SupplierProfile, sub_order.supplier_profile_id)
    sub_order.fulfilment_status = SupplierFulfilmentStatus.DELIVERED

    # Record & dispatch full refund cleanly
    refund = PaymentRefund(
        id=uuid.uuid4(),
        order_id=order_id,
        payment_attempt_id=uuid.UUID(init["id"]),
        provider="sandbox",
        idempotency_key=f"rev-ref-{uuid.uuid4()}",
        currency=ctx["currency"],
        amount=ctx["total_amount"],
        reason="admin_approved_return",
        status=PaymentRefundStatus.PENDING,
    )
    db_session.add(refund)
    db_session.commit()

    r_disp = isolated_client.post(
        f"/api/v1/admin/payments/refunds/{refund.id}/dispatch",
        json={"confirm_anomaly_refund": False},
        headers=admin_hdr,
    )
    assert r_disp.status_code == 200 and r_disp.json()["status"] == "succeeded"

    rec = isolated_client.get(
        "/api/v1/admin/finance/reconciliation", headers=admin_hdr
    ).json()
    assert rec["is_balanced"] is True
    assert Decimal(rec["total_commission_recognized"]) == Decimal("0.00")
    assert Decimal(rec["total_supplier_payable_remaining"]) == Decimal("0.00")

    earnings = isolated_client.get(
        f"/api/v1/admin/finance/suppliers/{sp.id}/earnings", headers=admin_hdr
    ).json()
    assert Decimal(earnings["available_payable_balance"]) == Decimal("0.00")


def test_razorpay_adapter_notifications_storage_malware_and_auth_security(
    isolated_client, db_session
):
    """Covers Razorpay adapter signature/paise/prod-fail-closed, notifications, malware guard, sessions, password change, and rate limiting."""
    # 1. Production Razorpay requires explicit live flag + credentials
    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            APP_ENV="production",
            DATABASE_URL="postgresql+psycopg://u:p@db:5432/prod",
            CORS_ORIGINS="https://exchange.khushi.in",
            JWT_SECRET_KEY="x9K#mP2$vL8@nQ4!wR7^tY1&zB5*cF3%hJ6",
            S3_BUCKET_NAME="khushi-prod-docs",
            PAYMENT_PROVIDER="razorpay",
            PAYMENT_LIVE_MODE_ENABLED=False,
        ).validate_production_ready()

    clear_payment_provider_cache()
    rzp_settings = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL="postgresql+psycopg://diksha6706@127.0.0.1:5432/khushi_marketplace_test",
        JWT_SECRET_KEY="test_only_secret_key_that_is_over_32_characters_long",
        PAYMENT_PROVIDER="razorpay",
        RAZORPAY_KEY_ID="rzp_test_12345",
        RAZORPAY_KEY_SECRET="rzp_secret_test",
        RAZORPAY_WEBHOOK_SECRET="rzp_wh_secret_at_least_32_chars_long",
    )
    calls = []

    def _mock_transport(method, path, body):
        calls.append((method, path, body))
        if path == "/v1/orders":
            return {"id": "order_RzpStub01"}
        return {"id": "rfnd_RzpStub01", "status": "processed"}

    rzp = RazorpayPaymentProvider(settings=rzp_settings, transport=_mock_transport)
    att_id = uuid.uuid4()
    intent = rzp.create_payment_intent(
        PaymentIntentRequest(
            attempt_id=att_id,
            order_id=uuid.uuid4(),
            order_number="KH-ORD-RZP1",
            amount=Decimal("250000.00"),
            currency="INR",
            idempotency_key="rzp-key-1",
        )
    )
    assert intent.provider_order_id == "order_RzpStub01"
    assert intent.client_action_payload["amount"] == 25000000

    wh_payload = json.dumps(
        {
            "event": "payment.captured",
            "event_id": "evt_rzp_1",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_Rzp1",
                        "order_id": "order_RzpStub01",
                        "amount": 25000000,
                        "currency": "INR",
                        "notes": {"attempt_id": str(att_id)},
                    }
                }
            },
        }
    ).encode("utf-8")
    wh_hdr = rzp.sign_webhook_payload(wh_payload)
    parsed = rzp.verify_and_parse_webhook(raw_body=wh_payload, headers=wh_hdr)
    assert parsed.event_type == "payment.captured"
    assert parsed.captured_amount == Decimal("250000.00")

    with pytest.raises(WebhookSignatureError):
        rzp.verify_and_parse_webhook(
            raw_body=wh_payload, headers={"X-Razorpay-Signature": "bad"}
        )

    # Without live flag / transport, network execution fails closed cleanly
    no_live_rzp = RazorpayPaymentProvider(settings=rzp_settings, transport=None)
    with pytest.raises(PaymentProviderDisabledError):
        no_live_rzp.create_refund(
            RefundCreateRequest(
                refund_id=uuid.uuid4(),
                payment_attempt_id=att_id,
                provider_payment_id="pay_Rzp1",
                amount=Decimal("100.00"),
                currency="INR",
                idempotency_key="rzp-ref-1",
                reason="test",
            )
        )

    # 2. Notifications + email delivery audit log + read endpoints
    clear_email_provider_cache()
    _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="s523notif")
    notifs = isolated_client.get(
        "/api/v1/notifications",
        headers={"Authorization": f"Bearer {ctx['buyer_token']}"},
    )
    assert notifs.status_code == 200
    assert notifs.json()["unread_count"] >= 1
    first_notif_id = notifs.json()["items"][0]["id"]
    assert (
        isolated_client.post(
            f"/api/v1/notifications/{first_notif_id}/read",
            headers={"Authorization": f"Bearer {ctx['buyer_token']}"},
        ).json()["is_read"]
        is True
    )
    emails = isolated_client.get(
        "/api/v1/admin/notifications/emails",
        headers={"Authorization": f"Bearer {ctx['admin_token']}"},
    )
    assert emails.status_code == 200 and len(emails.json()) >= 1

    # 3. EICAR malware guard & sessions / password rotation
    scanner = NoopMalwareScanner()
    assert (
        scanner.scan_bytes(
            b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!",
            filename="bad.pdf",
        ).clean
        is False
    )
    assert scanner.scan_bytes(b"%PDF-1.4 safe", filename="good.pdf").clean is True

    sess_res = isolated_client.get(
        "/api/v1/auth/sessions",
        headers={"Authorization": f"Bearer {ctx['buyer_token']}"},
    )
    assert sess_res.status_code == 200 and len(sess_res.json()) >= 1
    pw_res = isolated_client.post(
        "/api/v1/auth/change-password",
        json={
            "current_password": "StrongPass1",
            "new_password": "NewPassword456!",
        },
        headers={"Authorization": f"Bearer {ctx['buyer_token']}"},
    )
    assert pw_res.status_code == 204
    # Prior access JWT issued before password rotation is immediately rejected
    assert (
        isolated_client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {ctx['buyer_token']}"},
        ).status_code
        == 401
    )
    # Old password fails, new password works
    assert (
        isolated_client.post(
            "/api/v1/auth/login",
            json={"email": "buyer_s523notif@khushi.in", "password": "StrongPass1"},
        ).status_code
        == 401
    )
    assert (
        isolated_client.post(
            "/api/v1/auth/login",
            json={"email": "buyer_s523notif@khushi.in", "password": "NewPassword456!"},
        ).status_code
        == 200
    )

    # 4. Rate limiter blocks burst login exceeding threshold, prunes/evicts oldest buckets without wiping all state, and validates trusted proxy XFF
    from types import SimpleNamespace
    from app.core.rate_limit import SlidingWindowRateLimiter, resolve_client_ip

    rate_limiter.clear()
    for i in range(6):
        rate_limiter.hit(key="burst_test:127.0.0.1", max_requests=6, window_seconds=60)
    with pytest.raises(Exception) as exc_info:
        rate_limiter.hit(key="burst_test:127.0.0.1", max_requests=6, window_seconds=60)
    assert getattr(exc_info.value, "status_code", None) == 429

    bounded_rl = SlidingWindowRateLimiter(max_buckets=2)
    bounded_rl.hit(key="k1", max_requests=5, window_seconds=60)
    bounded_rl.hit(key="k2", max_requests=5, window_seconds=60)
    bounded_rl.hit(key="k3", max_requests=5, window_seconds=60)
    assert "k1" not in bounded_rl._buckets and "k2" in bounded_rl._buckets and "k3" in bounded_rl._buckets

    proxy_settings = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL="postgresql+psycopg://diksha6706@127.0.0.1:5432/khushi_marketplace_test",
        JWT_SECRET_KEY="test_only_secret_key_that_is_over_32_characters_long",
        TRUSTED_PROXY_HOSTS="10.0.0.10",
    )
    untrusted_req = SimpleNamespace(
        client=SimpleNamespace(host="198.51.100.77"),
        headers={"x-forwarded-for": "203.0.113.9"},
    )
    trusted_req = SimpleNamespace(
        client=SimpleNamespace(host="10.0.0.10"),
        headers={"x-forwarded-for": "203.0.113.9, 10.0.0.10"},
    )
    assert resolve_client_ip(untrusted_req, proxy_settings) == "198.51.100.77"
    assert resolve_client_ip(trusted_req, proxy_settings) == "203.0.113.9"

    # 5. Live upload route invokes malware guard and rejects EICAR-tainted PDF uploads
    draft_biz = isolated_client.post(
        "/api/v1/businesses",
        json={
            "account_type": "supplier",
            "legal_name": "EICAR Malware Guard Test Atelier",
            "country": "IN",
            "default_currency": "INR",
        },
        headers={"Authorization": f"Bearer {ctx['sup_token']}"},
    )
    assert draft_biz.status_code == 201, draft_biz.text
    draft_biz_id = draft_biz.json()["id"]
    prof_res = isolated_client.put(
        f"/api/v1/suppliers/businesses/{draft_biz_id}/profile",
        json={
            "display_name": "EICAR Guard Supplier",
            "registration_number": f"REG-EICAR-{draft_biz_id[:8]}",
            "tax_id": f"27AABCE{draft_biz_id[:4].upper()}1Z5",
            "contact_email": "eicar_guard@khushi.in",
            "contact_phone": "+919820099999",
            "address_line1": "Bharat Diamond Bourse, BKC",
            "city": "Mumbai",
            "postal_code": "400051",
        },
        headers={"Authorization": f"Bearer {ctx['sup_token']}"},
    )
    assert prof_res.status_code == 200, prof_res.text

    eicar_pdf = b"%PDF-1.4\nX5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!"
    bad_up = isolated_client.post(
        f"/api/v1/suppliers/businesses/{draft_biz_id}/documents",
        headers={"Authorization": f"Bearer {ctx['sup_token']}"},
        data={"document_type": "trade_license"},
        files={"file": ("eicar_kyc.pdf", eicar_pdf, "application/pdf")},
    )
    assert bad_up.status_code == 400
    assert "malware" in bad_up.json()["detail"].lower()


def test_settlement_refund_race_post_batch_refund_block_and_clawback_balance(
    isolated_client, db_session
):
    """Covers post-batch/pre-payout refund block, concurrent settlement vs refund race, idempotency conflict, and negative clawback balance."""
    from concurrent.futures import ThreadPoolExecutor
    from app.models.payment import PaymentRefund, PaymentRefundStatus
    from app.services.finance_service import SettlementBatchCreateRequest
    from app.services.payment_service import dispatch_pending_refund
    from app.models.user import User

    provider = _use_sandbox_provider()
    ctx1 = _setup_order_via_api(isolated_client, db_session, tag="s523race1")
    ctx2 = _setup_order_via_api(isolated_client, db_session, tag="s523race2")
    admin_hdr = {"Authorization": f"Bearer {ctx1['admin_token']}"}

    # Capture order1 and order2, advance order1 to delivered and order2 to delivered under same/separate suppliers
    sub1 = db_session.scalar(
        select(SupplierOrder).where(SupplierOrder.order_id == uuid.UUID(ctx1["order_id"]))
    )
    sp1 = db_session.get(SupplierProfile, sub1.supplier_profile_id)
    sup1_hdr = {"Authorization": f"Bearer {ctx1['sup_token']}"}

    # Add a second stone + order for sp1 so sp1 has aggregate positive balance even if order1 is refunded
    diamond_b = _create_published_diamond(
        isolated_client,
        sup_token=ctx1["sup_token"],
        biz_id=str(sp1.business_account_id),
        admin_token=ctx1["admin_token"],
        sku="SKU-SP1-SECOND",
        quantity_available=1,
        carat="2.000",
        price_per_carat="125000.0000",
    )
    order_b = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [{"source_type": "catalogue", "diamond_id": diamond_b, "quantity": 1}],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {ctx1['buyer_token']}",
            "Idempotency-Key": f"ord-b-{uuid.uuid4()}",
        },
    ).json()
    sub_b = db_session.scalar(
        select(SupplierOrder).where(SupplierOrder.order_id == uuid.UUID(order_b["id"]))
    )

    for ord_id_str, b_tok, s_hdr, s_row in [
        (ctx1["order_id"], ctx1["buyer_token"], sup1_hdr, sub1),
        (order_b["id"], ctx1["buyer_token"], sup1_hdr, sub_b),
    ]:
        init = isolated_client.post(
            f"/api/v1/orders/{ord_id_str}/payments/initiate",
            headers={
                "Authorization": f"Bearer {b_tok}",
                "Idempotency-Key": f"init-{ord_id_str}",
            },
        ).json()
        raw, hdr = _signed_raw_webhook(
            provider,
            {
                "event_id": f"evt_cap_{ord_id_str}",
                "event_type": "payment.captured",
                "attempt_id": init["id"],
                "provider_order_id": init["provider_order_id"],
                "provider_payment_id": f"pay_{ord_id_str[:8]}",
                "amount": str(ctx1["total_amount"]),
                "currency": "INR",
            },
        )
        assert isolated_client.post("/api/v1/payments/webhooks/sandbox", content=raw, headers=hdr).json()["status"] == "processed"
        for st in ["confirmed", "packed", "shipped", "delivered"]:
            body = {"target_status": st}
            if st == "shipped":
                body.update({"carrier_name": "Malca-Amit", "tracking_number": f"TRK-{ord_id_str[:6]}"})
            assert (
                isolated_client.post(
                    f"/api/v1/suppliers/businesses/{sp1.business_account_id}/orders/{s_row.id}/fulfilment",
                    json=body,
                    headers=s_hdr,
                ).status_code
                == 200
            )

    # Create & approve batch solely for sub1, verify changed-allocation Idempotency-Key replay fails with 409
    idem_k = f"batch-race-{uuid.uuid4()}"
    b1 = isolated_client.post(
        "/api/v1/admin/finance/settlements",
        json={
            "supplier_profile_id": str(sp1.id),
            "currency": "INR",
            "allocations": [{"supplier_order_id": str(sub1.id)}],
        },
        headers={**admin_hdr, "Idempotency-Key": idem_k},
    )
    assert b1.status_code == 201
    b1_id = b1.json()["id"]

    # Idempotency replay with different allocations returns 409
    b1_diff = isolated_client.post(
        "/api/v1/admin/finance/settlements",
        json={
            "supplier_profile_id": str(sp1.id),
            "currency": "INR",
            "allocations": [{"supplier_order_id": str(sub_b.id)}],
        },
        headers={**admin_hdr, "Idempotency-Key": idem_k},
    )
    assert b1_diff.status_code == 409

    assert isolated_client.post(f"/api/v1/admin/finance/settlements/{b1_id}/approve", headers=admin_hdr).status_code == 200

    # Refund order1 BEFORE batch payout (while order_b keeps aggregate supplier balance positive!)
    att1 = db_session.scalar(
        select(PaymentAttempt).where(PaymentAttempt.order_id == uuid.UUID(ctx1["order_id"]))
    )
    ref1 = PaymentRefund(
        id=uuid.uuid4(),
        order_id=uuid.UUID(ctx1["order_id"]),
        payment_attempt_id=att1.id,
        provider="sandbox",
        currency="INR",
        amount=ctx1["total_amount"],
        reason="pre_payout_refund_test",
        status=PaymentRefundStatus.PENDING,
        idempotency_key=f"ref-prepay-{uuid.uuid4()}",
        attempt_count=0,
    )
    db_session.add(ref1)
    db_session.commit()
    assert isolated_client.post(f"/api/v1/admin/payments/refunds/{ref1.id}/dispatch", json={}, headers=admin_hdr).status_code == 200

    # Even though order_b gives aggregate payable >= b1 amount, processing b1 MUST fail with 409 because sub1 was refunded
    proc_blocked = isolated_client.post(
        f"/api/v1/admin/finance/settlements/{b1_id}/process",
        json={"payout_reference": "UTR-SHOULD-BLOCK"},
        headers=admin_hdr,
    )
    assert proc_blocked.status_code == 409

    # Cancel b1 cleanly and settle sub_b in full, then issue post-settlement refund on sub_b -> verifies negative clawback balance!
    assert isolated_client.post(f"/api/v1/admin/finance/settlements/{b1_id}/cancel", json={"reason": "Sub1 refunded"}, headers=admin_hdr).status_code == 200
    b2 = isolated_client.post(
        "/api/v1/admin/finance/settlements",
        json={
            "supplier_profile_id": str(sp1.id),
            "currency": "INR",
            "allocations": [{"supplier_order_id": str(sub_b.id)}],
        },
        headers={**admin_hdr, "Idempotency-Key": f"settle-b-{uuid.uuid4()}"},
    ).json()
    assert isolated_client.post(f"/api/v1/admin/finance/settlements/{b2['id']}/approve", headers=admin_hdr).status_code == 200
    assert isolated_client.post(f"/api/v1/admin/finance/settlements/{b2['id']}/process", json={"payout_reference": "UTR-OK-B"}, headers=admin_hdr).status_code == 200

    att_b = db_session.scalar(
        select(PaymentAttempt).where(PaymentAttempt.order_id == uuid.UUID(order_b["id"]))
    )
    ref_b = PaymentRefund(
        id=uuid.uuid4(),
        order_id=uuid.UUID(order_b["id"]),
        payment_attempt_id=att_b.id,
        provider="sandbox",
        currency="INR",
        amount=Decimal(order_b["total_amount"]),
        reason="post_settlement_clawback",
        status=PaymentRefundStatus.PENDING,
        idempotency_key=f"ref-claw-{uuid.uuid4()}",
        attempt_count=0,
    )
    db_session.add(ref_b)
    db_session.commit()
    assert isolated_client.post(f"/api/v1/admin/payments/refunds/{ref_b.id}/dispatch", json={}, headers=admin_hdr).status_code == 200

    earnings = isolated_client.get(
        f"/api/v1/suppliers/businesses/{sp1.business_account_id}/earnings",
        headers=sup1_hdr,
    ).json()
    assert Decimal(earnings["available_payable_balance"]) < Decimal("0.00")

    # Concurrent settlement creation vs refund on ctx2 (one commits clean order refund or settlement, zero corruption)
    sub2 = db_session.scalar(
        select(SupplierOrder).where(SupplierOrder.order_id == uuid.UUID(ctx2["order_id"]))
    )
    sp2 = db_session.get(SupplierProfile, sub2.supplier_profile_id)
    init2 = isolated_client.post(
        f"/api/v1/orders/{ctx2['order_id']}/payments/initiate",
        headers={"Authorization": f"Bearer {ctx2['buyer_token']}", "Idempotency-Key": f"init2-{uuid.uuid4()}"},
    ).json()
    raw2, hdr2 = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_cap2_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init2["id"],
            "provider_order_id": init2["provider_order_id"],
            "provider_payment_id": "pay_race2",
            "amount": str(ctx2["total_amount"]),
            "currency": "INR",
        },
    )
    assert isolated_client.post("/api/v1/payments/webhooks/sandbox", content=raw2, headers=hdr2).json()["status"] == "processed"
    for st in ["confirmed", "packed", "shipped", "delivered"]:
        body = {"target_status": st}
        if st == "shipped":
            body.update({"carrier_name": "Malca-Amit", "tracking_number": "TRK-R2"})
        assert isolated_client.post(
            f"/api/v1/suppliers/businesses/{sp2.business_account_id}/orders/{sub2.id}/fulfilment",
            json=body,
            headers={"Authorization": f"Bearer {ctx2['sup_token']}"},
        ).status_code == 200

    att2 = db_session.scalar(
        select(PaymentAttempt).where(PaymentAttempt.order_id == uuid.UUID(ctx2["order_id"]))
    )
    ref2 = PaymentRefund(
        id=uuid.uuid4(),
        order_id=uuid.UUID(ctx2["order_id"]),
        payment_attempt_id=att2.id,
        provider="sandbox",
        currency="INR",
        amount=ctx2["total_amount"],
        reason="concurrent_race_refund",
        status=PaymentRefundStatus.PENDING,
        idempotency_key=f"ref-r2-{uuid.uuid4()}",
        attempt_count=0,
    )
    db_session.add(ref2)
    db_session.commit()

    adm_user = db_session.scalar(select(User).where(User.email == "adm_s523race2@khushi.in"))
    adm_user_id = adm_user.id

    def _create_batch():
        with TestSessionLocal() as s:
            u = s.get(User, adm_user_id)
            try:
                finance_service.create_settlement_batch(
                    s,
                    admin_user=u,
                    payload=SettlementBatchCreateRequest(
                        supplier_profile_id=sp2.id,
                        currency="INR",
                        allocations=[{"supplier_order_id": sub2.id}],
                    ),
                    raw_idempotency_key=f"race-set2-{uuid.uuid4()}",
                )
                return "settled_created"
            except Exception as exc:
                return getattr(exc, "status_code", 500)

    def _refund_order():
        from app.core.config import get_settings

        with TestSessionLocal() as s:
            dispatch_pending_refund(
                s,
                refund_id=ref2.id,
                provider=provider,
                settings=get_settings(),
                actor_user_id=adm_user_id,
            )
            return "refunded"

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_create_batch)
        f2 = pool.submit(_refund_order)
        results = [f1.result(), f2.result()]
    assert "refunded" in results
    assert results[0] in {"settled_created", 409}

    rec = isolated_client.get("/api/v1/admin/finance/reconciliation", headers=admin_hdr).json()
    assert rec["is_balanced"] is True


def test_multiple_partial_refunds_razorpay_events_and_admin_filters(
    isolated_client, db_session
):
    """Covers cumulative partial refund rounding to 0.00, Razorpay replay/refund parsing/collection, and Admin users/suppliers filters."""
    from datetime import UTC, datetime, timedelta
    from app.models.payment import PaymentRefund, PaymentRefundStatus

    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="s523part")
    admin_hdr = {"Authorization": f"Bearer {ctx['admin_token']}"}
    order_id = uuid.UUID(ctx["order_id"])

    init = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={"Authorization": f"Bearer {ctx['buyer_token']}", "Idempotency-Key": f"init-part-{uuid.uuid4()}"},
    ).json()
    raw, hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_cap_part_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init["id"],
            "provider_order_id": init["provider_order_id"],
            "provider_payment_id": "pay_part_1",
            "amount": str(ctx["total_amount"]),
            "currency": "INR",
        },
    )
    assert isolated_client.post("/api/v1/payments/webhooks/sandbox", content=raw, headers=hdr).json()["status"] == "processed"

    # Trigger 2 partial refunds with uneven split (100000.01 + 149999.99 = 250000.00)
    att = db_session.scalar(select(PaymentAttempt).where(PaymentAttempt.order_id == order_id))
    for idx, part_amt in enumerate([Decimal("100000.01"), Decimal("149999.99")], start=1):
        rf = PaymentRefund(
            id=uuid.uuid4(),
            order_id=order_id,
            payment_attempt_id=att.id,
            provider="sandbox",
            currency="INR",
            amount=part_amt,
            reason=f"partial_refund_rounding_{idx}",
            status=PaymentRefundStatus.PENDING,
            idempotency_key=f"part-ref-{part_amt}-{uuid.uuid4()}",
            attempt_count=0,
        )
        db_session.add(rf)
        db_session.commit()
        assert isolated_client.post(f"/api/v1/admin/payments/refunds/{rf.id}/dispatch", json={}, headers=admin_hdr).status_code == 200

    rec = isolated_client.get("/api/v1/admin/finance/reconciliation", headers=admin_hdr).json()
    assert rec["is_balanced"] is True
    assert Decimal(rec["total_commission_recognized"]) == Decimal("0.00")
    assert Decimal(rec["total_supplier_payable_remaining"]) == Decimal("0.00")

    # Admin users role filter & suppliers verification_status filter
    cust_users = isolated_client.get("/api/v1/admin/users?role=customer", headers=admin_hdr).json()
    assert cust_users["total"] >= 1 and all(u["role"] == "customer" for u in cust_users["items"])
    sup_apps = isolated_client.get("/api/v1/admin/suppliers?verification_status=approved", headers=admin_hdr).json()
    assert sup_apps["total"] >= 1 and all(s["verification_status"] == "approved" for s in sup_apps["items"])

    # Razorpay refund webhook, replay window, and collection fetch_payment_status
    rzp_settings = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL="postgresql+psycopg://diksha6706@127.0.0.1:5432/khushi_marketplace_test",
        JWT_SECRET_KEY="test_only_secret_key_that_is_over_32_characters_long",
        PAYMENT_PROVIDER="razorpay",
        RAZORPAY_KEY_ID="rzp_test_12345",
        RAZORPAY_KEY_SECRET="rzp_secret_test",
        RAZORPAY_WEBHOOK_SECRET="rzp_wh_secret_at_least_32_chars_long",
    )

    def _col_transport(method, path, body):
        _ = (method, path, body)
        return {
            "entity": "collection",
            "items": [
                {"id": "pay_fail", "order_id": "order_R1", "status": "failed", "amount": 25000000, "currency": "INR"},
                {"id": "pay_cap", "order_id": "order_R1", "status": "captured", "amount": 25000000, "currency": "INR"},
            ],
        }

    rzp = RazorpayPaymentProvider(settings=rzp_settings, transport=_col_transport)
    col_res = rzp.fetch_payment_status(attempt_id=uuid.uuid4(), provider_order_id="order_R1")
    assert col_res.status == "captured" and col_res.provider_payment_id == "pay_cap"

    now_ts = int(datetime.now(UTC).timestamp())
    refund_wh = json.dumps(
        {
            "event": "refund.processed",
            "event_id": "evt_rzp_ref_1",
            "created_at": now_ts,
            "payload": {
                "refund": {
                    "entity": {
                        "id": "rfnd_R1",
                        "payment_id": "pay_cap",
                        "amount": 500000,
                        "currency": "INR",
                        "notes": {"attempt_id": str(att.id)},
                    }
                }
            },
        }
    ).encode("utf-8")
    parsed_ref = rzp.verify_and_parse_webhook(raw_body=refund_wh, headers=rzp.sign_webhook_payload(refund_wh))
    assert parsed_ref.event_type == "refund.processed"
    assert parsed_ref.captured_amount == Decimal("5000.00")
    assert parsed_ref.provider_refund_id == "rfnd_R1"

    stale_wh = json.dumps(
        {
            "event": "payment.voided",
            "event_id": "evt_rzp_stale",
            "created_at": int((datetime.now(UTC) - timedelta(hours=2)).timestamp()),
            "payload": {"payment": {"entity": {"id": "pay_v1", "order_id": "order_R1"}}},
        }
    ).encode("utf-8")
    with pytest.raises(WebhookSignatureError):
        rzp.verify_and_parse_webhook(raw_body=stale_wh, headers=rzp.sign_webhook_payload(stale_wh))
