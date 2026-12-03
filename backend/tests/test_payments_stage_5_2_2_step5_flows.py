"""Stage 5.2.2 Step 5 Phase 5B: Cross-feature order, inventory, payment, webhook, void, and refund integration flows."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import threading
import uuid

from sqlalchemy import func, select

from app.core.payments import (
    PaymentProviderError,
    ProviderPaymentStatusResult,
    ProviderRefundResult,
)
from app.models.audit import AuditLog
from app.models.diamond import Diamond, DiamondListingStatus
from app.models.order import (
    InventoryReservation,
    Order,
    OrderPaymentStatus,
    OrderStatus,
    ReservationStatus,
    SupplierFulfilmentStatus,
    SupplierOrder,
)
from app.models.payment import (
    PaymentAttempt,
    PaymentAttemptStatus,
    PaymentRefund,
    PaymentRefundStatus,
    PaymentWebhookEvent,
    PaymentWebhookProcessingStatus,
)
from app.services.order_service import (
    cancel_unpaid_order,
    expire_stale_order_reservations,
)
from app.services.payment_service import (
    process_payment_webhook,
)
from tests.conftest import TestSessionLocal
from tests.test_enquiries_stage_5_1 import _create_published_diamond
from tests.test_orders_stage_5_2_1 import _shipping_payload
from tests.test_payment_api_stage_5_2_2_step4 import (
    _sandbox_api_settings,
    _setup_order_via_api,
    _signed_raw_webhook,
    _use_sandbox_provider,
)
from tests.test_security_phase_d import (
    _create_admin_token,
    _register_and_login,
    _setup_approved_supplier,
)


def test_flow_1_accepted_quotation_to_successful_payment(isolated_client, db_session):
    """Flow 1: Accepted quotation -> order conversion -> payment initiation -> signed capture -> single stock decrement."""
    provider = _use_sandbox_provider()
    admin_token = _create_admin_token(
        isolated_client, db_session, email="f1_adm@khushi.in"
    )
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="f1_sup@khushi.in",
        legal_name="Flow1 Solitaires",
        display_name="Flow1 Solitaires",
        admin_token=admin_token,
    )
    diamond_id = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        admin_token=admin_token,
        sku="FLOW1-QUOTE-01",
        carat="1.500",
        price_per_carat="300000.0000",
        quantity_available=4,
    )
    buyer_token, _ = _register_and_login(
        isolated_client,
        email="f1_buyer@khushi.in",
        full_name="Ananya Verma",
        role="customer",
    )

    enq_res = isolated_client.post(
        "/api/v1/enquiries",
        json={
            "diamond_id": diamond_id,
            "enquiry_type": "bulk_parcel",
            "requested_quantity": 2,
            "subject": "Quotation for 2 matching stones",
            "buyer_notes": "Please quote trade parcel price.",
        },
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert enq_res.status_code == 201
    enq_id = enq_res.json()["enquiry"]["id"]

    quote_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/enquiries/{enq_id}/quotations",
        json={
            "quoted_price_per_carat": "250000.0000",
            "currency": "INR",
            "valid_until": (datetime.now(UTC) + timedelta(days=5)).isoformat(),
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert quote_res.status_code == 201
    quote_id = quote_res.json()["enquiry"]["active_quotation"]["id"]
    quoted_total = Decimal(
        quote_res.json()["enquiry"]["active_quotation"]["quoted_total_price"]
    )

    acc_res = isolated_client.post(
        f"/api/v1/enquiries/{enq_id}/respond",
        json={"decision": "accepted"},
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert acc_res.status_code == 200

    db_session.expire_all()
    assert db_session.get(Diamond, uuid.UUID(diamond_id)).quantity_reserved == 0

    ord_res = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {
                    "source_type": "quotation",
                    "diamond_id": diamond_id,
                    "quotation_id": quote_id,
                }
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": f"f1-ord-{uuid.uuid4()}",
        },
    )
    assert ord_res.status_code == 201
    order_id = ord_res.json()["id"]
    assert Decimal(ord_res.json()["total_amount"]) == quoted_total

    init_res = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": f"f1-pay-{uuid.uuid4()}",
        },
    )
    assert init_res.status_code == 201
    init_data = init_res.json()

    cap_raw, cap_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f1_cap_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init_data["id"],
            "provider_order_id": init_data["provider_order_id"],
            "provider_payment_id": "sbx_pay_f1_1",
            "amount": str(quoted_total),
            "currency": "INR",
        },
    )
    wh_res = isolated_client.post(
        "/api/v1/payments/webhooks/sandbox", content=cap_raw, headers=cap_hdr
    )
    assert wh_res.status_code == 200
    assert wh_res.json()["status"] == "processed"

    db_session.expire_all()
    order_row = db_session.get(Order, uuid.UUID(order_id))
    att_row = db_session.get(PaymentAttempt, uuid.UUID(init_data["id"]))
    sup_order = db_session.scalar(
        select(SupplierOrder).where(SupplierOrder.order_id == uuid.UUID(order_id))
    )
    res_row = db_session.scalar(
        select(InventoryReservation).where(
            InventoryReservation.order_id == uuid.UUID(order_id)
        )
    )
    diamond_row = db_session.get(Diamond, uuid.UUID(diamond_id))

    assert order_row.order_status == OrderStatus.CONFIRMED
    assert order_row.payment_status == OrderPaymentStatus.CAPTURED
    assert att_row.status == PaymentAttemptStatus.CAPTURED
    assert att_row.captured_amount == quoted_total
    assert sup_order.fulfilment_status == SupplierFulfilmentStatus.AWAITING_CONFIRMATION
    assert res_row.status == ReservationStatus.CONSUMED
    assert diamond_row.quantity_available == 2
    assert diamond_row.quantity_reserved == 0


def test_flow_2_multi_supplier_and_multi_diamond_atomic_capture(
    isolated_client, db_session
):
    """Flow 2: Multi-supplier / multi-diamond orders commit atomically on valid capture and roll back cleanly on mismatch."""
    provider = _use_sandbox_provider()
    admin_token = _create_admin_token(
        isolated_client, db_session, email="f2_adm@khushi.in"
    )
    sup1_token, biz1_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="f2_sup1@khushi.in",
        legal_name="Flow2 Alpha Diamonds",
        display_name="Flow2 Alpha",
        admin_token=admin_token,
    )
    sup2_token, biz2_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="f2_sup2@khushi.in",
        legal_name="Flow2 Beta Diamonds",
        display_name="Flow2 Beta",
        admin_token=admin_token,
    )

    d1_id = _create_published_diamond(
        isolated_client,
        sup_token=sup1_token,
        biz_id=biz1_id,
        admin_token=admin_token,
        sku="F2-D1",
        carat="1.000",
        price_per_carat="200000.0000",
        quantity_available=3,
    )
    # Last unit on D2 to verify atomic sell-out flag (is_available=False, listing_status=PUBLISHED)
    d2_id = _create_published_diamond(
        isolated_client,
        sup_token=sup1_token,
        biz_id=biz1_id,
        admin_token=admin_token,
        sku="F2-D2",
        carat="1.500",
        price_per_carat="200000.0000",
        quantity_available=1,
    )
    d3_id = _create_published_diamond(
        isolated_client,
        sup_token=sup2_token,
        biz_id=biz2_id,
        admin_token=admin_token,
        sku="F2-D3",
        carat="2.000",
        price_per_carat="150000.0000",
        quantity_available=4,
    )

    buyer_token, _ = _register_and_login(
        isolated_client,
        email="f2_buyer@khushi.in",
        full_name="Kabir Malhotra",
        role="customer",
    )

    ord_res = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {"source_type": "catalogue", "diamond_id": d1_id, "quantity": 1},
                {"source_type": "catalogue", "diamond_id": d2_id, "quantity": 1},
                {"source_type": "catalogue", "diamond_id": d3_id, "quantity": 2},
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": f"f2-ord-{uuid.uuid4()}",
        },
    )
    assert ord_res.status_code == 201
    order_data = ord_res.json()
    order_id = uuid.UUID(order_data["id"])
    total_amount = Decimal(order_data["total_amount"])

    init_data = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": f"f2-pay-{uuid.uuid4()}",
        },
    ).json()

    cap_raw, cap_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f2_cap_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init_data["id"],
            "provider_order_id": init_data["provider_order_id"],
            "provider_payment_id": "sbx_pay_f2_multi",
            "amount": str(total_amount),
            "currency": "INR",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=cap_raw, headers=cap_hdr
        ).json()["status"]
        == "processed"
    )

    db_session.expire_all()
    order_row = db_session.get(Order, order_id)
    sub_rows = db_session.scalars(
        select(SupplierOrder).where(SupplierOrder.order_id == order_id)
    ).all()
    res_rows = db_session.scalars(
        select(InventoryReservation).where(InventoryReservation.order_id == order_id)
    ).all()
    d1 = db_session.get(Diamond, uuid.UUID(d1_id))
    d2 = db_session.get(Diamond, uuid.UUID(d2_id))
    d3 = db_session.get(Diamond, uuid.UUID(d3_id))

    assert order_row.order_status == OrderStatus.CONFIRMED
    assert order_row.payment_status == OrderPaymentStatus.CAPTURED
    assert len(sub_rows) == 2
    assert all(
        s.fulfilment_status == SupplierFulfilmentStatus.AWAITING_CONFIRMATION
        for s in sub_rows
    )
    assert len(res_rows) == 3
    assert all(r.status == ReservationStatus.CONSUMED for r in res_rows)
    assert (d1.quantity_available, d1.quantity_reserved) == (2, 0)
    assert (d2.quantity_available, d2.quantity_reserved) == (0, 0)
    assert d2.is_available is False and d2.listing_status == DiamondListingStatus.PUBLISHED
    assert (d3.quantity_available, d3.quantity_reserved) == (2, 0)

    # Atomic mismatch on multi-supplier order #2 -> zero partial inventory consumption across both suppliers
    ord2_res = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {"source_type": "catalogue", "diamond_id": d1_id, "quantity": 1},
                {"source_type": "catalogue", "diamond_id": d3_id, "quantity": 1},
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": f"f2-ord2-{uuid.uuid4()}",
        },
    )
    assert ord2_res.status_code == 201
    ord2_id = uuid.UUID(ord2_res.json()["id"])
    ord2_total = Decimal(ord2_res.json()["total_amount"])

    init2 = isolated_client.post(
        f"/api/v1/orders/{ord2_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": f"f2-pay2-{uuid.uuid4()}",
        },
    ).json()
    mm_raw, mm_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f2_mm_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init2["id"],
            "provider_order_id": init2["provider_order_id"],
            "provider_payment_id": "sbx_pay_f2_mm",
            "amount": str(ord2_total - Decimal("1000.00")),
            "currency": "INR",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=mm_raw, headers=mm_hdr
        ).json()["status"]
        == "processed"
    )

    db_session.expire_all()
    d1_after = db_session.get(Diamond, uuid.UUID(d1_id))
    d3_after = db_session.get(Diamond, uuid.UUID(d3_id))
    ord2_row = db_session.get(Order, ord2_id)
    sub2_rows = db_session.scalars(
        select(SupplierOrder).where(SupplierOrder.order_id == ord2_id)
    ).all()
    res2_rows = db_session.scalars(
        select(InventoryReservation).where(InventoryReservation.order_id == ord2_id)
    ).all()
    assert ord2_row.order_status == OrderStatus.REQUIRES_REFUND
    assert ord2_row.payment_status == OrderPaymentStatus.CAPTURE_MISMATCH
    assert all(s.fulfilment_status == SupplierFulfilmentStatus.CANCELLED for s in sub2_rows)
    assert all(r.status == ReservationStatus.RELEASED for r in res2_rows)
    assert (d1_after.quantity_available, d1_after.quantity_reserved) == (2, 0)
    assert (d3_after.quantity_available, d3_after.quantity_reserved) == (2, 0)


def test_flow_3_multiple_attempts_fail_then_succeed_then_delayed_capture_anomaly(
    isolated_client, db_session
):
    """Flow 3: Attempt 1 fails -> Attempt 2 captures -> delayed capture on Attempt 1 logs anomaly & refund without double decrement."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="f3multiatt")
    order_id = uuid.UUID(ctx["order_id"])

    att1 = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"f3-att1-{uuid.uuid4()}",
        },
    ).json()

    fail_raw, fail_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f3_fail1_{uuid.uuid4()}",
            "event_type": "payment.failed",
            "attempt_id": att1["id"],
            "provider_order_id": att1["provider_order_id"],
            "provider_payment_id": "sbx_pay_f3_1",
            "failure_code": "insufficient_funds",
            "failure_reason": "Insufficient funds.",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=fail_raw, headers=fail_hdr
        ).json()["status"]
        == "processed"
    )

    # Attempt 2 succeeds
    att2 = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"f3-att2-{uuid.uuid4()}",
        },
    ).json()
    assert att2["id"] != att1["id"]

    cap2_raw, cap2_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f3_cap2_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": att2["id"],
            "provider_order_id": att2["provider_order_id"],
            "provider_payment_id": "sbx_pay_f3_2",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=cap2_raw, headers=cap2_hdr
        ).json()["status"]
        == "processed"
    )

    # Delayed capture for Attempt 1 arrives after Order is already CONFIRMED / CAPTURED
    late1_raw, late1_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f3_late1_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": att1["id"],
            "provider_order_id": att1["provider_order_id"],
            "provider_payment_id": "sbx_pay_f3_1",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=late1_raw, headers=late1_hdr
        ).json()["status"]
        == "processed"
    )

    db_session.expire_all()
    order_row = db_session.get(Order, order_id)
    att1_row = db_session.get(PaymentAttempt, uuid.UUID(att1["id"]))
    att2_row = db_session.get(PaymentAttempt, uuid.UUID(att2["id"]))
    diamond_row = db_session.get(Diamond, ctx["diamond_id"])
    refund_row = db_session.scalar(
        select(PaymentRefund).where(PaymentRefund.payment_attempt_id == att1_row.id)
    )

    assert order_row.order_status == OrderStatus.CONFIRMED
    assert order_row.payment_status == OrderPaymentStatus.CAPTURED
    assert att2_row.status == PaymentAttemptStatus.CAPTURED
    assert att1_row.status == PaymentAttemptStatus.CAPTURE_ANOMALY
    assert (diamond_row.quantity_available, diamond_row.quantity_reserved) == (1, 0)
    assert refund_row is not None
    assert refund_row.status == PaymentRefundStatus.REQUIRES_MANUAL_INTERVENTION
    assert refund_row.reason == "duplicate_capture_on_paid_order"


def test_flow_4_capture_after_cancellation_or_void_active_and_expired(
    isolated_client, db_session
):
    """Flow 4: Valid payment.cancelled / payment.voided followed by capture triggers anomaly/late-capture refund without stock decrement."""
    provider = _use_sandbox_provider()

    # 4A: payment.cancelled on AUTHORIZED attempt -> active reservation -> late capture enters Branch 2B
    ctx_a = _setup_order_via_api(isolated_client, db_session, tag="f4a")
    init_a = isolated_client.post(
        f"/api/v1/orders/{ctx_a['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx_a['buyer_token']}",
            "Idempotency-Key": f"f4a-init-{uuid.uuid4()}",
        },
    ).json()

    auth_a_raw, auth_a_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f4a_auth_{uuid.uuid4()}",
            "event_type": "payment.authorized",
            "attempt_id": init_a["id"],
            "provider_order_id": init_a["provider_order_id"],
            "provider_payment_id": "sbx_pay_f4a",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=auth_a_raw, headers=auth_a_hdr
        ).json()["status"]
        == "processed"
    )

    can_a_raw, can_a_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f4a_can_{uuid.uuid4()}",
            "event_type": "payment.cancelled",
            "attempt_id": init_a["id"],
            "provider_order_id": init_a["provider_order_id"],
            "provider_payment_id": "sbx_pay_f4a",
            "failure_reason": "Cancelled by gateway.",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=can_a_raw, headers=can_a_hdr
        ).json()["status"]
        == "processed"
    )

    db_session.expire_all()
    att_a = db_session.get(PaymentAttempt, uuid.UUID(init_a["id"]))
    ord_a = db_session.get(Order, uuid.UUID(ctx_a["order_id"]))
    assert att_a.status == PaymentAttemptStatus.CANCELLED
    assert ord_a.order_status == OrderStatus.PENDING_PAYMENT
    assert ord_a.payment_status == OrderPaymentStatus.FAILED

    cap_a_raw, cap_a_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f4a_cap_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init_a["id"],
            "provider_order_id": init_a["provider_order_id"],
            "provider_payment_id": "sbx_pay_f4a",
            "amount": str(ctx_a["total_amount"]),
            "currency": ctx_a["currency"],
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=cap_a_raw, headers=cap_a_hdr
        ).json()["status"]
        == "processed"
    )

    db_session.expire_all()
    att_a = db_session.get(PaymentAttempt, uuid.UUID(init_a["id"]))
    ord_a = db_session.get(Order, uuid.UUID(ctx_a["order_id"]))
    res_a = db_session.scalar(
        select(InventoryReservation).where(
            InventoryReservation.order_id == uuid.UUID(ctx_a["order_id"])
        )
    )
    diamond_a = db_session.get(Diamond, ctx_a["diamond_id"])
    ref_a = db_session.scalar(
        select(PaymentRefund).where(PaymentRefund.payment_attempt_id == att_a.id)
    )
    audit_a = db_session.scalar(
        select(AuditLog).where(
            AuditLog.entity_id == ord_a.id,
            AuditLog.action == "payment_capture_after_void_anomaly",
        )
    )
    assert att_a.status == PaymentAttemptStatus.CAPTURE_ANOMALY
    assert ord_a.order_status == OrderStatus.REQUIRES_REFUND
    assert ord_a.payment_status == OrderPaymentStatus.CAPTURE_MISMATCH
    assert res_a.status == ReservationStatus.RELEASED
    assert (diamond_a.quantity_available, diamond_a.quantity_reserved) == (2, 0)
    assert ref_a is not None
    assert ref_a.status == PaymentRefundStatus.REQUIRES_MANUAL_INTERVENTION
    assert ref_a.reason == "capture_after_attempt_cancelled_or_voided"
    assert audit_a is not None

    # 4B: payment.voided followed by reservation expiry -> late capture triggers auto-refund recovery without stock consumption
    ctx_b = _setup_order_via_api(isolated_client, db_session, tag="f4b")
    init_b = isolated_client.post(
        f"/api/v1/orders/{ctx_b['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx_b['buyer_token']}",
            "Idempotency-Key": f"f4b-init-{uuid.uuid4()}",
        },
    ).json()

    auth_b_raw, auth_b_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f4b_auth_{uuid.uuid4()}",
            "event_type": "payment.authorized",
            "attempt_id": init_b["id"],
            "provider_order_id": init_b["provider_order_id"],
            "provider_payment_id": "sbx_pay_f4b",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=auth_b_raw, headers=auth_b_hdr
        ).json()["status"]
        == "processed"
    )

    void_b_raw, void_b_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f4b_void_{uuid.uuid4()}",
            "event_type": "payment.voided",
            "attempt_id": init_b["id"],
            "provider_order_id": init_b["provider_order_id"],
            "provider_payment_id": "sbx_pay_f4b",
            "failure_reason": "Authorization voided.",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=void_b_raw, headers=void_b_hdr
        ).json()["status"]
        == "processed"
    )

    # Expire reservation clock, then late capture arrives
    ord_b_row = db_session.get(Order, uuid.UUID(ctx_b["order_id"]))
    ord_b_row.reservation_expires_at = datetime.now(UTC) - timedelta(minutes=2)
    db_session.commit()

    cap_b_raw, cap_b_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f4b_cap_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init_b["id"],
            "provider_order_id": init_b["provider_order_id"],
            "provider_payment_id": "sbx_pay_f4b",
            "amount": str(ctx_b["total_amount"]),
            "currency": ctx_b["currency"],
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=cap_b_raw, headers=cap_b_hdr
        ).json()["status"]
        == "processed"
    )

    db_session.expire_all()
    ord_b_after = db_session.get(Order, uuid.UUID(ctx_b["order_id"]))
    res_b_after = db_session.scalar(
        select(InventoryReservation).where(
            InventoryReservation.order_id == uuid.UUID(ctx_b["order_id"])
        )
    )
    diamond_b_after = db_session.get(Diamond, ctx_b["diamond_id"])
    ref_b = db_session.scalar(
        select(PaymentRefund).where(
            PaymentRefund.order_id == uuid.UUID(ctx_b["order_id"])
        )
    )
    assert ord_b_after.order_status == OrderStatus.CANCELLED
    assert ord_b_after.payment_status == OrderPaymentStatus.REFUNDED
    assert res_b_after.status == ReservationStatus.EXPIRED
    assert (diamond_b_after.quantity_available, diamond_b_after.quantity_reserved) == (2, 0)
    assert ref_b is not None and ref_b.status == PaymentRefundStatus.SUCCEEDED


def test_flow_5_provider_reconciliation_outcomes_and_retry_recovery(
    isolated_client, db_session
):
    """Flow 5: Reconcile handles authorized, cancelled, failed, captured, mismatched IDs, and timeout->same-key/reconcile recovery."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="f5rec")
    order_id = uuid.UUID(ctx["order_id"])
    recon_url = f"/api/v1/orders/{order_id}/payments/reconcile"

    # Low-priority polish #1: retryable timeout preserves INITIATED; same-key retry populates provider_order_id cleanly
    retry_key = f"f5-retry-{uuid.uuid4()}"
    original_create = provider.create_payment_intent
    call_counter = {"count": 0}

    def _timeout_once_then_succeed(req):
        call_counter["count"] += 1
        if call_counter["count"] == 1:
            raise PaymentProviderError(
                code="gateway_timeout", message="Timed out.", retryable=True
            )
        return original_create(req)

    provider.create_payment_intent = _timeout_once_then_succeed  # type: ignore[method-assign]
    r_timeout = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={"Authorization": f"Bearer {ctx['buyer_token']}", "Idempotency-Key": retry_key},
    )
    assert r_timeout.status_code == 502

    r_retry = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={"Authorization": f"Bearer {ctx['buyer_token']}", "Idempotency-Key": retry_key},
    )
    assert r_retry.status_code == 201
    att1_data = r_retry.json()
    att1_id = uuid.UUID(att1_data["id"])
    assert att1_data["status"] == "pending_customer_action"
    assert att1_data["provider_order_id"] is not None
    assert att1_data["provider_order_id"].startswith("sbx_ord_")
    provider.create_payment_intent = original_create  # type: ignore[method-assign]

    # 1. Reconcile reports authorized
    provider.set_payment_outcome(
        att1_id,
        ProviderPaymentStatusResult(
            provider="sandbox",
            status="authorized",
            attempt_id=att1_id,
            provider_order_id=att1_data["provider_order_id"],
            provider_payment_id="sbx_pay_f5_1",
            captured_amount=None,
            captured_currency=None,
            failure_code=None,
            failure_reason=None,
        ),
    )
    rec_auth = isolated_client.post(
        recon_url, headers={"Authorization": f"Bearer {ctx['buyer_token']}"}
    )
    assert rec_auth.status_code == 200
    assert rec_auth.json()["attempt"]["status"] == "authorized"
    assert rec_auth.json()["payment_status"] == "authorized"

    # 2. Reconcile reports inconsistent identifiers -> 409 and untouched AUTHORIZED
    provider.set_payment_outcome(
        att1_id,
        ProviderPaymentStatusResult(
            provider="sandbox",
            status="cancelled",
            attempt_id=att1_id,
            provider_order_id="sbx_ord_conflict_f5",
            provider_payment_id="sbx_pay_f5_1",
            captured_amount=None,
            captured_currency=None,
            failure_code="voided",
            failure_reason="Conflicting order ID.",
        ),
    )
    assert (
        isolated_client.post(
            recon_url, headers={"Authorization": f"Bearer {ctx['buyer_token']}"}
        ).status_code
        == 409
    )

    # 3. Reconcile reports cancelled with valid IDs -> CANCELLED and OrderPaymentStatus=FAILED
    provider.set_payment_outcome(
        att1_id,
        ProviderPaymentStatusResult(
            provider="sandbox",
            status="cancelled",
            attempt_id=att1_id,
            provider_order_id=att1_data["provider_order_id"],
            provider_payment_id="sbx_pay_f5_1",
            captured_amount=None,
            captured_currency=None,
            failure_code="voided",
            failure_reason="Voided cleanly.",
        ),
    )
    rec_can = isolated_client.post(
        recon_url, headers={"Authorization": f"Bearer {ctx['buyer_token']}"}
    )
    assert rec_can.status_code == 200
    assert rec_can.json()["attempt"]["status"] == "cancelled"
    assert rec_can.json()["payment_status"] == "failed"

    # 4. New attempt -> reconcile reports failed
    att2_data = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"f5-att2-{uuid.uuid4()}",
        },
    ).json()
    att2_id = uuid.UUID(att2_data["id"])
    provider.set_payment_outcome(
        att2_id,
        ProviderPaymentStatusResult(
            provider="sandbox",
            status="failed",
            attempt_id=att2_id,
            provider_order_id=att2_data["provider_order_id"],
            provider_payment_id="sbx_pay_f5_2",
            captured_amount=None,
            captured_currency=None,
            failure_code="card_declined",
            failure_reason="Declined.",
        ),
    )
    rec_fail = isolated_client.post(
        recon_url, headers={"Authorization": f"Bearer {ctx['buyer_token']}"}
    )
    assert rec_fail.status_code == 200
    assert rec_fail.json()["attempt"]["status"] == "failed"

    # 5. New attempt crash recovery (INITIATED + not_found -> reconcile recovers intent) then captured
    att3_data = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"f5-att3-{uuid.uuid4()}",
        },
    ).json()
    att3_id = uuid.UUID(att3_data["id"])
    att3_row = db_session.get(PaymentAttempt, att3_id)
    att3_row.status = PaymentAttemptStatus.INITIATED
    att3_row.provider_order_id = None
    db_session.commit()
    with provider._lock:
        provider._payment_outcomes.pop(att3_id, None)
        provider._intents_by_idempotency.pop(f"{order_id}:{att3_row.idempotency_key}", None)

    rec_recover = isolated_client.post(
        recon_url, headers={"Authorization": f"Bearer {ctx['buyer_token']}"}
    )
    assert rec_recover.status_code == 200
    assert rec_recover.json()["attempt"]["status"] == "pending_customer_action"
    recovered_ord_id = rec_recover.json()["attempt"]["provider_order_id"]
    assert recovered_ord_id is not None

    provider.set_payment_outcome(
        att3_id,
        ProviderPaymentStatusResult(
            provider="sandbox",
            status="captured",
            attempt_id=att3_id,
            provider_order_id=recovered_ord_id,
            provider_payment_id="sbx_pay_f5_3",
            captured_amount=ctx["total_amount"],
            captured_currency=ctx["currency"],
            failure_code=None,
            failure_reason=None,
        ),
    )
    rec_cap = isolated_client.post(
        recon_url, headers={"Authorization": f"Bearer {ctx['buyer_token']}"}
    )
    assert rec_cap.status_code == 200
    assert rec_cap.json()["order_status"] == "confirmed"
    assert rec_cap.json()["payment_status"] == "captured"
    assert db_session.get(Diamond, ctx["diamond_id"]).quantity_available == 1


def test_flow_6_webhook_security_idempotency_and_concurrent_duplicates(
    isolated_client, db_session
):
    """Flow 6: Rejects invalid HMAC, replay TTL, oversized >256KB, bad decimals, mismatched IDs; handles unknown/unmatched/concurrent duplicates safely."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="f6wh")
    order_id = uuid.UUID(ctx["order_id"])

    init = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"f6-init-{uuid.uuid4()}",
        },
    ).json()
    att_id = uuid.UUID(init["id"])

    # Invalid HMAC -> 401
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox",
            content=b'{"event_id":"e1","event_type":"payment.captured"}',
            headers={"X-Khushi-Signature": f"t={int(datetime.now(UTC).timestamp())},v1={'0'*64}"},
        ).status_code
        == 401
    )

    # Replayed old timestamp -> 401
    old_ts = datetime.now(UTC) - timedelta(seconds=600)
    stale_raw = (
        f'{{"event_id":"evt_f6_stale_{uuid.uuid4()}","event_type":"payment.authorized","attempt_id":"{init["id"]}"}}'
    ).encode("utf-8")
    stale_hdr = {
        **provider.sign_webhook_payload(stale_raw, timestamp=int(old_ts.timestamp())),
        "Content-Type": "application/json",
    }
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=stale_raw, headers=stale_hdr
        ).status_code
        == 401
    )

    # Oversized >256 KB -> 413
    big_raw, big_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f6_big_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "blob": "x" * (257 * 1024),
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=big_raw, headers=big_hdr
        ).status_code
        == 413
    )

    # Negative / malformed amount -> 422
    neg_raw, neg_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f6_neg_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init["id"],
            "amount": "-100.00",
            "currency": "INR",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=neg_raw, headers=neg_hdr
        ).status_code
        == 422
    )

    # Unknown event type -> ignored; unmatched target -> unmatched; mismatched IDs -> failed
    ign_raw, ign_hdr = _signed_raw_webhook(
        provider,
        {"event_id": f"evt_f6_ign_{uuid.uuid4()}", "event_type": "dispute.opened"},
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=ign_raw, headers=ign_hdr
        ).json()["status"]
        == "ignored"
    )
    unm_raw, unm_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f6_unm_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": str(uuid.uuid4()),
            "amount": "100.00",
            "currency": "INR",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=unm_raw, headers=unm_hdr
        ).json()["status"]
        == "unmatched"
    )
    mm_raw, mm_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f6_mm_{uuid.uuid4()}",
            "event_type": "payment.cancelled",
            "attempt_id": init["id"],
            "provider_order_id": "sbx_ord_mismatch_f6",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=mm_raw, headers=mm_hdr
        ).json()["status"]
        == "failed"
    )

    # None of the above altered Order/Attempt/Diamond state
    db_session.expire_all()
    assert db_session.get(Order, order_id).order_status == OrderStatus.PENDING_PAYMENT
    assert (
        db_session.get(PaymentAttempt, att_id).status
        == PaymentAttemptStatus.PENDING_CUSTOMER_ACTION
    )
    assert db_session.get(Diamond, ctx["diamond_id"]).quantity_available == 2

    # Wrong currency capture triggers CAPTURE_MISMATCH anomaly without decrementing stock
    ctx_curr = _setup_order_via_api(isolated_client, db_session, tag="f6curr")
    init_curr = isolated_client.post(
        f"/api/v1/orders/{ctx_curr['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx_curr['buyer_token']}",
            "Idempotency-Key": f"f6-curr-{uuid.uuid4()}",
        },
    ).json()
    curr_raw, curr_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f6_curr_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init_curr["id"],
            "provider_order_id": init_curr["provider_order_id"],
            "provider_payment_id": "sbx_pay_f6_usd",
            "amount": str(ctx_curr["total_amount"]),
            "currency": "USD",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=curr_raw, headers=curr_hdr
        ).json()["status"]
        == "processed"
    )
    db_session.expire_all()
    assert db_session.get(Diamond, ctx_curr["diamond_id"]).quantity_available == 2
    assert (
        db_session.get(Order, uuid.UUID(ctx_curr["order_id"])).payment_status
        == OrderPaymentStatus.CAPTURE_MISMATCH
    )

    # Concurrent duplicate valid capture webhooks -> exactly one processed, one duplicate, stock decremented once
    dup_event_id = f"evt_f6_conc_dup_{uuid.uuid4()}"
    dup_raw, dup_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": dup_event_id,
            "event_type": "payment.captured",
            "attempt_id": init["id"],
            "provider_order_id": init["provider_order_id"],
            "provider_payment_id": "sbx_pay_f6_ok",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )
    barrier = threading.Barrier(2)
    settings = _sandbox_api_settings()

    def _run_wh():
        with TestSessionLocal() as s:
            barrier.wait(timeout=10)
            _, outcome = process_payment_webhook(
                s, raw_body=dup_raw, headers=dup_hdr, provider=provider, settings=settings
            )
            return outcome

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted([f.result() for f in [pool.submit(_run_wh), pool.submit(_run_wh)]])
    assert outcomes == ["duplicate", "processed"]

    # Same event_id + altered payload -> 409 digest conflict
    altered_raw, altered_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": dup_event_id,
            "event_type": "payment.captured",
            "attempt_id": init["id"],
            "provider_order_id": init["provider_order_id"],
            "provider_payment_id": "sbx_pay_f6_altered",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=altered_raw, headers=altered_hdr
        ).status_code
        == 409
    )

    db_session.expire_all()
    assert db_session.get(Diamond, ctx["diamond_id"]).quantity_available == 1


def test_flow_7_concurrent_capture_and_void_and_cancel_race(isolated_client, db_session):
    """Flow 7: Real concurrent capture vs void webhook AND capture vs cancel race serialize cleanly under canonical locks."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(
        isolated_client, db_session, tag="f7void", quantity_available=1, order_quantity=1
    )
    order_id = uuid.UUID(ctx["order_id"])

    init = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"f7-init-{uuid.uuid4()}",
        },
    ).json()
    att_id = uuid.UUID(init["id"])

    # Move attempt to AUTHORIZED
    auth_raw, auth_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f7_auth_{uuid.uuid4()}",
            "event_type": "payment.authorized",
            "attempt_id": init["id"],
            "provider_order_id": init["provider_order_id"],
            "provider_payment_id": "sbx_pay_f7",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=auth_raw, headers=auth_hdr
        ).json()["status"]
        == "processed"
    )

    cap_raw, cap_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f7_cap_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init["id"],
            "provider_order_id": init["provider_order_id"],
            "provider_payment_id": "sbx_pay_f7",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )
    void_raw, void_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f7_void_{uuid.uuid4()}",
            "event_type": "payment.voided",
            "attempt_id": init["id"],
            "provider_order_id": init["provider_order_id"],
            "provider_payment_id": "sbx_pay_f7",
            "failure_reason": "Concurrent void test.",
        },
    )

    barrier = threading.Barrier(2)
    settings = _sandbox_api_settings()

    def _run_cap():
        with TestSessionLocal() as s:
            barrier.wait(timeout=10)
            return process_payment_webhook(
                s, raw_body=cap_raw, headers=cap_hdr, provider=provider, settings=settings
            )[1]

    def _run_void():
        with TestSessionLocal() as s:
            barrier.wait(timeout=10)
            return process_payment_webhook(
                s, raw_body=void_raw, headers=void_hdr, provider=provider, settings=settings
            )[1]

    with ThreadPoolExecutor(max_workers=2) as pool:
        cap_out = pool.submit(_run_cap)
        void_out = pool.submit(_run_void)
        assert cap_out.result() == "processed"
        assert void_out.result() == "processed"

    db_session.expire_all()
    order_row = db_session.get(Order, order_id)
    att_row = db_session.get(PaymentAttempt, att_id)
    sub_row = db_session.scalar(
        select(SupplierOrder).where(SupplierOrder.order_id == order_id)
    )
    res_row = db_session.scalar(
        select(InventoryReservation).where(InventoryReservation.order_id == order_id)
    )
    diamond_row = db_session.get(Diamond, ctx["diamond_id"])
    refund_cnt = db_session.scalar(
        select(func.count(PaymentRefund.id)).where(PaymentRefund.order_id == order_id)
    )

    assert order_row.order_status in {OrderStatus.CONFIRMED, OrderStatus.REQUIRES_REFUND}
    if order_row.order_status == OrderStatus.CONFIRMED:
        assert att_row.status == PaymentAttemptStatus.CAPTURED
        assert order_row.payment_status == OrderPaymentStatus.CAPTURED
        assert sub_row.fulfilment_status == SupplierFulfilmentStatus.AWAITING_CONFIRMATION
        assert res_row.status == ReservationStatus.CONSUMED
        assert (diamond_row.quantity_available, diamond_row.quantity_reserved) == (0, 0)
        assert refund_cnt == 0
    else:
        assert att_row.status == PaymentAttemptStatus.CAPTURE_ANOMALY
        assert order_row.payment_status == OrderPaymentStatus.CAPTURE_MISMATCH
        assert sub_row.fulfilment_status == SupplierFulfilmentStatus.CANCELLED
        assert res_row.status == ReservationStatus.RELEASED
        assert (diamond_row.quantity_available, diamond_row.quantity_reserved) == (1, 0)
        assert refund_cnt == 1

    # Low-priority polish #2: explicitly assert reservation state in concurrent cancel_unpaid_order vs capture race
    ctx2 = _setup_order_via_api(isolated_client, db_session, tag="f7canrace")
    ord2_id = uuid.UUID(ctx2["order_id"])
    init2 = isolated_client.post(
        f"/api/v1/orders/{ord2_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx2['buyer_token']}",
            "Idempotency-Key": f"f7-can-{uuid.uuid4()}",
        },
    ).json()
    cap2_raw, cap2_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f7_can_cap_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init2["id"],
            "provider_order_id": init2["provider_order_id"],
            "provider_payment_id": "sbx_pay_f7_can",
            "amount": str(ctx2["total_amount"]),
            "currency": ctx2["currency"],
        },
    )
    barrier2 = threading.Barrier(2)

    def _run_cancel():
        with TestSessionLocal() as s:
            buyer_u = s.get(
                type(db_session.get(Order, ord2_id).buyer_user),
                db_session.get(Order, ord2_id).buyer_user_id,
            )
            barrier2.wait(timeout=10)
            try:
                cancel_unpaid_order(s, order_id=ord2_id, buyer_user=buyer_u)
                return "cancelled"
            except Exception:
                return "blocked"

    def _run_cap2():
        with TestSessionLocal() as s:
            barrier2.wait(timeout=10)
            return process_payment_webhook(
                s, raw_body=cap2_raw, headers=cap2_hdr, provider=provider, settings=settings
            )[1]

    with ThreadPoolExecutor(max_workers=2) as pool:
        c_f = pool.submit(_run_cancel)
        p_f = pool.submit(_run_cap2)
        assert p_f.result() == "processed"
        _ = c_f.result()

    db_session.expire_all()
    ord2_after = db_session.get(Order, ord2_id)
    res2_after = db_session.scalar(
        select(InventoryReservation).where(InventoryReservation.order_id == ord2_id)
    )
    if ord2_after.order_status == OrderStatus.CONFIRMED:
        assert res2_after.status == ReservationStatus.CONSUMED
    else:
        assert ord2_after.order_status in {OrderStatus.CANCELLED, OrderStatus.REQUIRES_REFUND}
        assert res2_after.status == ReservationStatus.RELEASED


def test_flow_8_refund_recovery_lease_recheck_and_manual_intervention(
    isolated_client, db_session
):
    """Flow 8: Covers retryable refund failure -> recovery, stale PROCESSING lease recheck without duplicate create_refund, and manual intervention gating."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="f8ref")
    order_id = uuid.UUID(ctx["order_id"])

    init = isolated_client.post(
        f"/api/v1/orders/{order_id}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"f8-init-{uuid.uuid4()}",
        },
    ).json()

    # Trigger mismatch anomaly refund (starts as REQUIRES_MANUAL_INTERVENTION)
    mm_raw, mm_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f8_mm_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init["id"],
            "provider_order_id": init["provider_order_id"],
            "provider_payment_id": "sbx_pay_f8",
            "amount": str(ctx["total_amount"] - Decimal("500.00")),
            "currency": ctx["currency"],
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=mm_raw, headers=mm_hdr
        ).json()["status"]
        == "processed"
    )

    refund_row = db_session.scalar(
        select(PaymentRefund).where(PaymentRefund.order_id == order_id)
    )
    assert refund_row.status == PaymentRefundStatus.REQUIRES_MANUAL_INTERVENTION

    dispatch_url = f"/api/v1/admin/payments/refunds/{refund_row.id}/dispatch"
    admin_hdr = {"Authorization": f"Bearer {ctx['admin_token']}"}

    # Blocked without explicit confirmation
    assert (
        isolated_client.post(
            dispatch_url, json={"confirm_anomaly_refund": False}, headers=admin_hdr
        ).status_code
        == 409
    )

    # Program retryable provider failure -> persists FAILED cleanly (without creating duplicate rows)
    provider.set_refund_outcome(
        refund_row.idempotency_key,
        PaymentProviderError(code="timeout", message="Refund timeout.", retryable=True),
    )
    r_fail = isolated_client.post(
        dispatch_url, json={"confirm_anomaly_refund": True}, headers=admin_hdr
    )
    assert r_fail.status_code == 200
    assert r_fail.json()["status"] == "failed"
    db_session.expire_all()
    refund_after_fail = db_session.get(PaymentRefund, refund_row.id)
    assert refund_after_fail.status == PaymentRefundStatus.FAILED
    assert refund_after_fail.last_dispatched_at is not None

    # Active PROCESSING lease conflict -> 409
    refund_after_fail.status = PaymentRefundStatus.PROCESSING
    refund_after_fail.last_dispatched_at = datetime.now(UTC)
    db_session.commit()
    assert (
        isolated_client.post(
            dispatch_url, json={"confirm_anomaly_refund": True}, headers=admin_hdr
        ).status_code
        == 409
    )

    # Stale PROCESSING lease (>lease TTL) where provider already succeeded -> fetch_refund_status completes WITHOUT duplicate create_refund!
    refund_after_fail.last_dispatched_at = datetime.now(UTC) - timedelta(minutes=15)
    db_session.commit()
    with provider._lock:
        provider._refunds_by_idempotency[refund_row.idempotency_key] = ProviderRefundResult(
            provider="sandbox",
            status="succeeded",
            provider_refund_id="sbx_ref_crash_recovered",
            provider_payment_id="sbx_pay_f8",
            amount=refund_row.amount,
            currency=refund_row.currency,
            failure_code=None,
            failure_reason=None,
        )

    create_calls = {"count": 0}
    orig_create_ref = provider.create_refund

    def _spy_create_refund(req):
        create_calls["count"] += 1
        return orig_create_ref(req)

    provider.create_refund = _spy_create_refund  # type: ignore[method-assign]
    try:
        r_stale_rec = isolated_client.post(
            dispatch_url, json={"confirm_anomaly_refund": True}, headers=admin_hdr
        )
        assert r_stale_rec.status_code == 200
        assert r_stale_rec.json()["status"] == "succeeded"
        assert r_stale_rec.json()["provider_refund_id"] == "sbx_ref_crash_recovered"
        assert create_calls["count"] == 0

        # Idempotent repeat dispatch on already SUCCEEDED refund
        r_idem = isolated_client.post(
            dispatch_url, json={"confirm_anomaly_refund": True}, headers=admin_hdr
        )
        assert r_idem.status_code == 200
        assert r_idem.json()["status"] == "succeeded"
        assert create_calls["count"] == 0
    finally:
        provider.create_refund = orig_create_ref  # type: ignore[method-assign]

    # Also verify FAILED -> retry dispatch actually executes create_refund once cleanly
    ctx2 = _setup_order_via_api(isolated_client, db_session, tag="f8ref2")
    init2 = isolated_client.post(
        f"/api/v1/orders/{ctx2['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx2['buyer_token']}",
            "Idempotency-Key": f"f8-init2-{uuid.uuid4()}",
        },
    ).json()
    mm2_raw, mm2_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f8_mm2_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init2["id"],
            "provider_order_id": init2["provider_order_id"],
            "provider_payment_id": "sbx_pay_f8_2",
            "amount": str(ctx2["total_amount"] - Decimal("250.00")),
            "currency": ctx2["currency"],
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=mm2_raw, headers=mm2_hdr
        ).json()["status"]
        == "processed"
    )
    ref2 = db_session.scalar(
        select(PaymentRefund).where(PaymentRefund.order_id == uuid.UUID(ctx2["order_id"]))
    )
    provider.set_refund_outcome(
        ref2.idempotency_key,
        PaymentProviderError(code="timeout", message="Retryable failure", retryable=True),
    )
    r2_fail = isolated_client.post(
        f"/api/v1/admin/payments/refunds/{ref2.id}/dispatch",
        json={"confirm_anomaly_refund": True},
        headers=admin_hdr,
    )
    assert r2_fail.status_code == 200 and r2_fail.json()["status"] == "failed"
    r2_ok = isolated_client.post(
        f"/api/v1/admin/payments/refunds/{ref2.id}/dispatch",
        json={"confirm_anomaly_refund": True},
        headers=admin_hdr,
    )
    assert r2_ok.status_code == 200 and r2_ok.json()["status"] == "succeeded"


def test_flow_9_retry_expiry_and_cancel_after_authorization_void(
    isolated_client, db_session
):
    """Flow 9: AUTHORIZED blocks cancel/expiry/retry until verified void; after void supports retry, expiry, and buyer cancel safely."""
    provider = _use_sandbox_provider()

    # 9A: AUTHORIZED protection -> payment.voided -> buyer retry -> successful capture
    ctx_a = _setup_order_via_api(isolated_client, db_session, tag="f9a")
    init_a1 = isolated_client.post(
        f"/api/v1/orders/{ctx_a['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx_a['buyer_token']}",
            "Idempotency-Key": f"f9a-1-{uuid.uuid4()}",
        },
    ).json()
    auth_a_raw, auth_a_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f9a_auth_{uuid.uuid4()}",
            "event_type": "payment.authorized",
            "attempt_id": init_a1["id"],
            "provider_order_id": init_a1["provider_order_id"],
            "provider_payment_id": "sbx_pay_f9a_1",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=auth_a_raw, headers=auth_a_hdr
        ).json()["status"]
        == "processed"
    )

    # Protected while AUTHORIZED: cancel 409, second attempt 409, expiry skipped
    assert (
        isolated_client.post(
            f"/api/v1/orders/{ctx_a['order_id']}/cancel",
            json={"reason": "Buyer tried cancelling while authorized"},
            headers={"Authorization": f"Bearer {ctx_a['buyer_token']}"},
        ).status_code
        == 409
    )
    assert (
        isolated_client.post(
            f"/api/v1/orders/{ctx_a['order_id']}/payments/initiate",
            headers={
                "Authorization": f"Bearer {ctx_a['buyer_token']}",
                "Idempotency-Key": f"f9a-blocked-{uuid.uuid4()}",
            },
        ).status_code
        == 409
    )

    void_a_raw, void_a_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f9a_void_{uuid.uuid4()}",
            "event_type": "payment.voided",
            "attempt_id": init_a1["id"],
            "provider_order_id": init_a1["provider_order_id"],
            "provider_payment_id": "sbx_pay_f9a_1",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=void_a_raw, headers=void_a_hdr
        ).json()["status"]
        == "processed"
    )

    # Buyer retries cleanly after verified void and completes payment
    init_a2 = isolated_client.post(
        f"/api/v1/orders/{ctx_a['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx_a['buyer_token']}",
            "Idempotency-Key": f"f9a-2-{uuid.uuid4()}",
        },
    )
    assert init_a2.status_code == 201
    init_a2_data = init_a2.json()
    cap_a2_raw, cap_a2_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f9a_cap2_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": init_a2_data["id"],
            "provider_order_id": init_a2_data["provider_order_id"],
            "provider_payment_id": "sbx_pay_f9a_2",
            "amount": str(ctx_a["total_amount"]),
            "currency": ctx_a["currency"],
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=cap_a2_raw, headers=cap_a2_hdr
        ).json()["status"]
        == "processed"
    )
    db_session.expire_all()
    assert (
        db_session.get(Order, uuid.UUID(ctx_a["order_id"])).order_status
        == OrderStatus.CONFIRMED
    )
    assert db_session.get(Diamond, ctx_a["diamond_id"]).quantity_available == 1

    # 9B: Reservation expiry after void -> order EXPIRED & releases stock, blocking expired reservation reuse
    ctx_b = _setup_order_via_api(isolated_client, db_session, tag="f9b")
    init_b = isolated_client.post(
        f"/api/v1/orders/{ctx_b['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx_b['buyer_token']}",
            "Idempotency-Key": f"f9b-1-{uuid.uuid4()}",
        },
    ).json()
    auth_b_raw, auth_b_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f9b_auth_{uuid.uuid4()}",
            "event_type": "payment.authorized",
            "attempt_id": init_b["id"],
            "provider_order_id": init_b["provider_order_id"],
            "provider_payment_id": "sbx_pay_f9b",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=auth_b_raw, headers=auth_b_hdr
        ).json()["status"]
        == "processed"
    )

    ord_b_row = db_session.get(Order, uuid.UUID(ctx_b["order_id"]))
    ord_b_row.reservation_expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()

    # While AUTHORIZED, expiry cannot expire the order
    assert expire_stale_order_reservations(db_session, order_ids=[ord_b_row.id]) == 0

    void_b_raw, void_b_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_f9b_void_{uuid.uuid4()}",
            "event_type": "payment.voided",
            "attempt_id": init_b["id"],
            "provider_order_id": init_b["provider_order_id"],
            "provider_payment_id": "sbx_pay_f9b",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=void_b_raw, headers=void_b_hdr
        ).json()["status"]
        == "processed"
    )

    # After void, GET lazy expiry expires the reservation & cancels the order cleanly, blocking retry
    get_status = isolated_client.get(
        f"/api/v1/orders/{ctx_b['order_id']}/payments",
        headers={"Authorization": f"Bearer {ctx_b['buyer_token']}"},
    )
    assert get_status.status_code == 200
    assert get_status.json()["order_status"] == "cancelled"
    assert (
        isolated_client.post(
            f"/api/v1/orders/{ctx_b['order_id']}/payments/initiate",
            headers={
                "Authorization": f"Bearer {ctx_b['buyer_token']}",
                "Idempotency-Key": f"f9b-expired-{uuid.uuid4()}",
            },
        ).status_code
        == 409
    )
    db_session.expire_all()
    res_b_expired = db_session.scalar(
        select(InventoryReservation).where(
            InventoryReservation.order_id == uuid.UUID(ctx_b["order_id"])
        )
    )
    assert res_b_expired.status == ReservationStatus.EXPIRED
    assert db_session.get(Diamond, ctx_b["diamond_id"]).quantity_reserved == 0

    # 9C: Buyer order cancellation after authorization void
    ctx_c = _setup_order_via_api(isolated_client, db_session, tag="f9c")
    init_c = isolated_client.post(
        f"/api/v1/orders/{ctx_c['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx_c['buyer_token']}",
            "Idempotency-Key": f"f9c-1-{uuid.uuid4()}",
        },
    ).json()
    for ev_type, suffix in [("payment.authorized", "auth"), ("payment.cancelled", "can")]:
        raw_b, hdr_b = _signed_raw_webhook(
            provider,
            {
                "event_id": f"evt_f9c_{suffix}_{uuid.uuid4()}",
                "event_type": ev_type,
                "attempt_id": init_c["id"],
                "provider_order_id": init_c["provider_order_id"],
                "provider_payment_id": "sbx_pay_f9c",
            },
        )
        assert (
            isolated_client.post(
                "/api/v1/payments/webhooks/sandbox", content=raw_b, headers=hdr_b
            ).json()["status"]
            == "processed"
        )
    can_order_res = isolated_client.post(
        f"/api/v1/orders/{ctx_c['order_id']}/cancel",
        json={"reason": "Buyer cancelled after void"},
        headers={"Authorization": f"Bearer {ctx_c['buyer_token']}"},
    )
    assert can_order_res.status_code == 200
    assert can_order_res.json()["order_status"] == "cancelled"
    assert (
        isolated_client.post(
            f"/api/v1/orders/{ctx_c['order_id']}/payments/initiate",
            headers={
                "Authorization": f"Bearer {ctx_c['buyer_token']}",
                "Idempotency-Key": f"f9c-after-can-{uuid.uuid4()}",
            },
        ).status_code
        == 409
    )
