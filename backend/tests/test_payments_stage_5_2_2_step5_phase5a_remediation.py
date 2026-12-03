"""Stage 5.2.2 Step 5 Phase 5A remediation: M1 identifier consistency, L1 protected attempts, L2 sandbox authorized."""

from decimal import Decimal
import uuid

from sqlalchemy import select

from app.core.payments import (
    PaymentIntentRequest,
    ProviderPaymentStatusResult,
    SandboxPaymentProvider,
    clear_payment_provider_cache,
)
from app.models.audit import AuditLog
from app.models.diamond import Diamond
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
    PaymentWebhookEvent,
    PaymentWebhookProcessingStatus,
)
from app.services.payment_service import (
    _apply_verified_cancelled_under_canonical_locks,
    _apply_verified_failure_under_canonical_locks,
    _has_other_protected_attempt,
    process_payment_webhook,
)
from tests.test_payment_api_stage_5_2_2_step4 import (
    _sandbox_api_settings,
    _setup_order_via_api,
    _signed_raw_webhook,
    _use_sandbox_provider,
)


def test_l2_sandbox_payment_authorized_outcome_and_capture_preservation():
    """L2: payment.authorized updates sandbox outcome cleanly without overwriting captured or conflicting IDs."""
    clear_payment_provider_cache()
    provider = SandboxPaymentProvider(settings=_sandbox_api_settings())
    attempt_id = uuid.uuid4()
    order_id = uuid.uuid4()

    intent = provider.create_payment_intent(
        PaymentIntentRequest(
            attempt_id=attempt_id,
            order_id=order_id,
            order_number="KH-ORD-L2-01",
            amount=Decimal("420000.00"),
            currency="INR",
            idempotency_key="l2-auth-intent-01",
        )
    )
    assert provider.fetch_payment_status(attempt_id=attempt_id).status == "pending"

    auth_payload = {
        "event_id": f"evt_auth_{uuid.uuid4()}",
        "event_type": "payment.authorized",
        "attempt_id": str(attempt_id),
        "provider_order_id": intent.provider_order_id,
        "provider_payment_id": "sbx_pay_l2_01",
    }
    raw_auth, hdr_auth = _signed_raw_webhook(provider, auth_payload)
    # _signed_raw_webhook uses current epoch timestamp; keep now aligned with default None.
    verified_auth = provider.verify_and_parse_webhook(raw_body=raw_auth, headers=hdr_auth)
    assert verified_auth.event_type == "payment.authorized"

    status_after_auth = provider.fetch_payment_status(attempt_id=attempt_id)
    assert status_after_auth.status == "authorized"
    assert status_after_auth.provider_order_id == intent.provider_order_id
    assert status_after_auth.provider_payment_id == "sbx_pay_l2_01"

    # Conflicting provider_payment_id webhook must NOT overwrite stored sandbox outcome
    conflict_payload = {
        "event_id": f"evt_auth_conf_{uuid.uuid4()}",
        "event_type": "payment.cancelled",
        "attempt_id": str(attempt_id),
        "provider_order_id": intent.provider_order_id,
        "provider_payment_id": "sbx_pay_different",
    }
    raw_conf, hdr_conf = _signed_raw_webhook(provider, conflict_payload)
    provider.verify_and_parse_webhook(raw_body=raw_conf, headers=hdr_conf)
    assert provider.fetch_payment_status(attempt_id=attempt_id).status == "authorized"
    assert provider.fetch_payment_status(attempt_id=attempt_id).provider_payment_id == "sbx_pay_l2_01"

    # Capture succeeds and later delayed payment.authorized must NOT downgrade captured outcome
    cap_payload = {
        "event_id": f"evt_cap_{uuid.uuid4()}",
        "event_type": "payment.captured",
        "attempt_id": str(attempt_id),
        "provider_order_id": intent.provider_order_id,
        "provider_payment_id": "sbx_pay_l2_01",
        "amount": "420000.00",
        "currency": "INR",
    }
    raw_cap, hdr_cap = _signed_raw_webhook(provider, cap_payload)
    provider.verify_and_parse_webhook(raw_body=raw_cap, headers=hdr_cap)
    assert provider.fetch_payment_status(attempt_id=attempt_id).status == "captured"

    late_auth_payload = {
        "event_id": f"evt_late_auth_{uuid.uuid4()}",
        "event_type": "payment.authorized",
        "attempt_id": str(attempt_id),
        "provider_order_id": intent.provider_order_id,
        "provider_payment_id": "sbx_pay_l2_01",
    }
    raw_late, hdr_late = _signed_raw_webhook(provider, late_auth_payload)
    provider.verify_and_parse_webhook(raw_body=raw_late, headers=hdr_late)
    status_final = provider.fetch_payment_status(attempt_id=attempt_id)
    assert status_final.status == "captured"
    assert status_final.captured_amount == Decimal("420000.00")

    # Also verifies standalone attempt without pre-existing create_payment_intent entry
    orphan_attempt = uuid.uuid4()
    orphan_raw, orphan_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_auth_orphan_{uuid.uuid4()}",
            "event_type": "payment.authorized",
            "attempt_id": str(orphan_attempt),
            "provider_order_id": "sbx_ord_orphan",
            "provider_payment_id": "sbx_pay_orphan",
        },
    )
    provider.verify_and_parse_webhook(raw_body=orphan_raw, headers=orphan_hdr)
    orphan_status = provider.fetch_payment_status(attempt_id=orphan_attempt)
    assert orphan_status.status == "authorized"
    assert orphan_status.provider_order_id == "sbx_ord_orphan"
    assert orphan_status.provider_payment_id == "sbx_pay_orphan"


def test_l1_protected_initiated_and_pending_customer_action_block_order_failed_status(
    isolated_client, db_session
):
    """L1: failure/cancellation of another attempt never flips OrderPaymentStatus to FAILED when INITIATED/PENDING_CUSTOMER_ACTION exists."""
    _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="l1prot")

    init_res = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"l1-init-{uuid.uuid4()}",
        },
    )
    assert init_res.status_code == 201
    pending_att = db_session.get(PaymentAttempt, uuid.UUID(init_res.json()["id"]))
    assert pending_att is not None
    assert pending_att.status == PaymentAttemptStatus.PENDING_CUSTOMER_ACTION

    order_row = db_session.get(Order, uuid.UUID(ctx["order_id"]))
    assert order_row is not None
    assert order_row.payment_status == OrderPaymentStatus.PAYMENT_PENDING

    # Construct an in-memory secondary stale attempt (not inserted so partial unique index stays clean)
    stale_att = PaymentAttempt(
        id=uuid.uuid4(),
        order_id=order_row.id,
        buyer_user_id=order_row.buyer_user_id,
        provider="sandbox",
        idempotency_key="stale-key",
        currency=order_row.currency,
        amount=order_row.total_amount,
        status=PaymentAttemptStatus.PENDING_CUSTOMER_ACTION,
    )

    assert _has_other_protected_attempt(
        [pending_att, stale_att], exclude_attempt_id=stale_att.id
    ) is True

    # 1. Cancel stale attempt while sibling is PENDING_CUSTOMER_ACTION -> order stays PAYMENT_PENDING
    _apply_verified_cancelled_under_canonical_locks(
        db_session,
        locked_order=order_row,
        locked_attempts=[pending_att, stale_att],
        target_attempt=stale_att,
        provider_order_id=None,
        provider_payment_id=None,
        failure_code="voided_old",
        failure_reason="Voided stale attempt.",
        actor_user_id=None,
        ip_address=None,
    )
    assert order_row.payment_status == OrderPaymentStatus.PAYMENT_PENDING

    # 2. Fail another stale attempt while sibling is INITIATED -> order stays PAYMENT_PENDING
    pending_att.status = PaymentAttemptStatus.INITIATED
    stale_att_2 = PaymentAttempt(
        id=uuid.uuid4(),
        order_id=order_row.id,
        buyer_user_id=order_row.buyer_user_id,
        provider="sandbox",
        idempotency_key="stale-key-2",
        currency=order_row.currency,
        amount=order_row.total_amount,
        status=PaymentAttemptStatus.INITIATED,
    )
    assert _has_other_protected_attempt(
        [pending_att, stale_att_2], exclude_attempt_id=stale_att_2.id
    ) is True
    _apply_verified_failure_under_canonical_locks(
        db_session,
        locked_order=order_row,
        locked_attempts=[pending_att, stale_att_2],
        target_attempt=stale_att_2,
        provider_order_id=None,
        provider_payment_id=None,
        failure_code="failed_old",
        failure_reason="Failed stale attempt.",
        actor_user_id=None,
        ip_address=None,
    )
    assert order_row.payment_status == OrderPaymentStatus.PAYMENT_PENDING


def test_m1_webhook_identifier_mismatch_rejects_without_mutation_and_audits(
    isolated_client, db_session
):
    """M1: Mismatched attempt_id/provider_order_id/provider_payment_id fails safely with zero DB mutations."""
    provider = _use_sandbox_provider()
    ctx1 = _setup_order_via_api(isolated_client, db_session, tag="m1wh1")
    ctx2 = _setup_order_via_api(isolated_client, db_session, tag="m1wh2")

    init1 = isolated_client.post(
        f"/api/v1/orders/{ctx1['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx1['buyer_token']}",
            "Idempotency-Key": f"m1-1-{uuid.uuid4()}",
        },
    ).json()
    init2 = isolated_client.post(
        f"/api/v1/orders/{ctx2['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx2['buyer_token']}",
            "Idempotency-Key": f"m1-2-{uuid.uuid4()}",
        },
    ).json()

    att1_id = uuid.UUID(init1["id"])
    att2_id = uuid.UUID(init2["id"])
    order1_id = uuid.UUID(ctx1["order_id"])
    diamond1_id = ctx1["diamond_id"]

    # Authorize attempt1 cleanly so provider_payment_id is bound on DB row
    auth_raw, auth_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_m1_auth1_{uuid.uuid4()}",
            "event_type": "payment.authorized",
            "attempt_id": str(att1_id),
            "provider_order_id": init1["provider_order_id"],
            "provider_payment_id": "sbx_pay_att1_real",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox", content=auth_raw, headers=auth_hdr
        ).json()["status"]
        == "processed"
    )

    # 1. Mismatched attempt_id (att1) + provider_order_id (from att2)
    evt_ord_mismatch = f"evt_m1_ord_mm_{uuid.uuid4()}"
    bad_ord_raw, bad_ord_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": evt_ord_mismatch,
            "event_type": "payment.cancelled",
            "attempt_id": str(att1_id),
            "provider_order_id": init2["provider_order_id"],
            "provider_payment_id": "sbx_pay_att1_real",
        },
    )
    res1 = isolated_client.post(
        "/api/v1/payments/webhooks/sandbox", content=bad_ord_raw, headers=bad_ord_hdr
    )
    assert res1.status_code == 200
    assert res1.json()["status"] == "failed"

    # Replaying identical mismatched webhook preserves deduplication ("duplicate")
    res1_dup = isolated_client.post(
        "/api/v1/payments/webhooks/sandbox", content=bad_ord_raw, headers=bad_ord_hdr
    )
    assert res1_dup.status_code == 200
    assert res1_dup.json()["status"] == "duplicate"

    # Same event_id with altered payload still rejected with 409 digest conflict
    tampered_raw, tampered_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": evt_ord_mismatch,
            "event_type": "payment.cancelled",
            "attempt_id": str(att1_id),
            "provider_order_id": init1["provider_order_id"],
            "provider_payment_id": "sbx_pay_att1_real",
        },
    )
    assert (
        isolated_client.post(
            "/api/v1/payments/webhooks/sandbox",
            content=tampered_raw,
            headers=tampered_hdr,
        ).status_code
        == 409
    )

    # 2. Mismatched attempt_id (att1) + provider_payment_id (wrong payment ID)
    evt_pay_mismatch = f"evt_m1_pay_mm_{uuid.uuid4()}"
    bad_pay_raw, bad_pay_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": evt_pay_mismatch,
            "event_type": "payment.voided",
            "attempt_id": str(att1_id),
            "provider_order_id": init1["provider_order_id"],
            "provider_payment_id": "sbx_pay_wrong_owner",
        },
    )
    res2 = isolated_client.post(
        "/api/v1/payments/webhooks/sandbox", content=bad_pay_raw, headers=bad_pay_hdr
    )
    assert res2.status_code == 200
    assert res2.json()["status"] == "failed"

    # 3. Unknown attempt_id paired with att2's provider_order_id -> caught as attempt_id_mismatch
    evt_unknown_att = f"evt_m1_unk_att_{uuid.uuid4()}"
    unk_att_raw, unk_att_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": evt_unknown_att,
            "event_type": "payment.captured",
            "attempt_id": str(uuid.uuid4()),
            "provider_order_id": init2["provider_order_id"],
            "provider_payment_id": "sbx_pay_cross",
            "amount": str(ctx2["total_amount"]),
            "currency": ctx2["currency"],
        },
    )
    res3 = isolated_client.post(
        "/api/v1/payments/webhooks/sandbox", content=unk_att_raw, headers=unk_att_hdr
    )
    assert res3.status_code == 200
    assert res3.json()["status"] == "failed"

    # 4. Completely unresolved attempt -> UNMATCHED (never PROCESSED)
    evt_unmatched = f"evt_m1_unm_{uuid.uuid4()}"
    unm_raw, unm_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": evt_unmatched,
            "event_type": "payment.cancelled",
            "attempt_id": str(uuid.uuid4()),
            "provider_order_id": "sbx_ord_nonexistent_123",
        },
    )
    res4 = isolated_client.post(
        "/api/v1/payments/webhooks/sandbox", content=unm_raw, headers=unm_hdr
    )
    assert res4.status_code == 200
    assert res4.json()["status"] == "unmatched"

    # Verify zero mutations across attempts, orders, reservations, and diamond stock
    db_session.expire_all()
    att1 = db_session.get(PaymentAttempt, att1_id)
    att2 = db_session.get(PaymentAttempt, att2_id)
    order1 = db_session.get(Order, order1_id)
    order2 = db_session.get(Order, uuid.UUID(ctx2["order_id"]))
    diamond1 = db_session.get(Diamond, diamond1_id)
    res_row1 = db_session.scalar(
        select(InventoryReservation).where(InventoryReservation.order_id == order1_id)
    )

    assert att1 is not None and att1.status == PaymentAttemptStatus.AUTHORIZED
    assert att1.provider_order_id == init1["provider_order_id"]
    assert att1.provider_payment_id == "sbx_pay_att1_real"
    assert att2 is not None and att2.status == PaymentAttemptStatus.PENDING_CUSTOMER_ACTION
    assert order1 is not None
    assert order1.order_status == OrderStatus.PENDING_PAYMENT
    assert order1.payment_status == OrderPaymentStatus.AUTHORIZED
    assert order2 is not None
    assert order2.order_status == OrderStatus.PENDING_PAYMENT
    assert order2.payment_status == OrderPaymentStatus.PAYMENT_PENDING
    assert diamond1 is not None and diamond1.quantity_available == 2 and diamond1.quantity_reserved == 1
    assert res_row1 is not None and res_row1.status == ReservationStatus.ACTIVE

    # Verify webhook outcomes & audit records persisted cleanly
    wh_rows = {
        row.provider_event_id: row
        for row in db_session.scalars(
            select(PaymentWebhookEvent).where(
                PaymentWebhookEvent.provider_event_id.in_(
                    [evt_ord_mismatch, evt_pay_mismatch, evt_unknown_att, evt_unmatched]
                )
            )
        ).all()
    }
    assert wh_rows[evt_ord_mismatch].processing_status == PaymentWebhookProcessingStatus.FAILED
    assert wh_rows[evt_ord_mismatch].order_id is None
    assert "provider_order_id" in (wh_rows[evt_ord_mismatch].processing_error or "")
    assert wh_rows[evt_pay_mismatch].processing_status == PaymentWebhookProcessingStatus.FAILED
    assert "provider_payment_id" in (wh_rows[evt_pay_mismatch].processing_error or "")
    assert wh_rows[evt_unknown_att].processing_status == PaymentWebhookProcessingStatus.FAILED
    assert "attempt_id_mismatch" in (wh_rows[evt_unknown_att].processing_error or "")
    assert wh_rows[evt_unmatched].processing_status == PaymentWebhookProcessingStatus.UNMATCHED

    mismatch_audits = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "payment_webhook_identifier_mismatch")
    ).all()
    assert len(mismatch_audits) >= 3
    unmatched_audits = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "payment_webhook_unmatched")
    ).all()
    assert len(unmatched_audits) >= 1


def test_m1_webhook_missing_attempt_even_if_refund_matches_order_never_marked_processed(
    isolated_client, db_session
):
    """M1: A payment event resolving an order without a matching PaymentAttempt records UNMATCHED, never PROCESSED."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="m1noatt")
    init = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"m1-noatt-{uuid.uuid4()}",
        },
    ).json()

    # Construct INITIATED attempt with NULL provider IDs and try binding another attempt's provider_order_id
    ctx_other = _setup_order_via_api(isolated_client, db_session, tag="m1other")
    init_other = isolated_client.post(
        f"/api/v1/orders/{ctx_other['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx_other['buyer_token']}",
            "Idempotency-Key": f"m1-other-{uuid.uuid4()}",
        },
    ).json()

    att_row = db_session.get(PaymentAttempt, uuid.UUID(init["id"]))
    assert att_row is not None
    att_row.status = PaymentAttemptStatus.INITIATED
    att_row.provider_order_id = None
    db_session.commit()

    cross_raw, cross_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_m1_cross_owner_{uuid.uuid4()}",
            "event_type": "payment.cancelled",
            "attempt_id": str(att_row.id),
            "provider_order_id": init_other["provider_order_id"],
        },
    )
    wh_row, outcome = process_payment_webhook(
        db_session,
        raw_body=cross_raw,
        headers=cross_hdr,
        provider=provider,
        settings=_sandbox_api_settings(),
    )
    assert outcome == "failed"
    assert wh_row.processing_status == PaymentWebhookProcessingStatus.FAILED
    assert "provider_order_id_belongs_to_another_attempt" in (
        wh_row.processing_error or ""
    )

    db_session.expire_all()
    assert db_session.get(PaymentAttempt, att_row.id).status == PaymentAttemptStatus.INITIATED

    # Unresolved refund event without matching refund record also returns UNMATCHED (never PROCESSED)
    unm_refund_raw, unm_refund_hdr = _signed_raw_webhook(
        provider,
        {
            "event_id": f"evt_m1_unm_refund_{uuid.uuid4()}",
            "event_type": "refund.processed",
            "attempt_id": str(att_row.id),
            "provider_refund_id": "sbx_ref_does_not_exist",
        },
    )
    wh_ref_unm, ref_outcome = process_payment_webhook(
        db_session,
        raw_body=unm_refund_raw,
        headers=unm_refund_hdr,
        provider=provider,
        settings=_sandbox_api_settings(),
    )
    assert ref_outcome == "unmatched"
    assert wh_ref_unm.processing_status == PaymentWebhookProcessingStatus.UNMATCHED


def test_m1_reconciliation_identifier_mismatch_rejects_and_audits(
    isolated_client, db_session
):
    """M1: reconcile_order_payment rejects conflicting provider attempt/order/payment IDs with 409, audit log, and zero mutation."""
    provider = _use_sandbox_provider()
    ctx = _setup_order_via_api(isolated_client, db_session, tag="m1rec")

    init = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/initiate",
        headers={
            "Authorization": f"Bearer {ctx['buyer_token']}",
            "Idempotency-Key": f"m1-rec-{uuid.uuid4()}",
        },
    ).json()
    att_id = uuid.UUID(init["id"])
    order_id = uuid.UUID(ctx["order_id"])

    # First bind provider_payment_id cleanly via authorized outcome
    provider.set_payment_outcome(
        att_id,
        ProviderPaymentStatusResult(
            provider="sandbox",
            status="authorized",
            attempt_id=att_id,
            provider_order_id=init["provider_order_id"],
            provider_payment_id="sbx_pay_rec_valid",
            captured_amount=None,
            captured_currency=None,
            failure_code=None,
            failure_reason=None,
        ),
    )
    ok_rec = isolated_client.post(
        f"/api/v1/orders/{ctx['order_id']}/payments/reconcile",
        headers={"Authorization": f"Bearer {ctx['buyer_token']}"},
    )
    assert ok_rec.status_code == 200
    assert ok_rec.json()["attempt"]["status"] == "authorized"

    # Now simulate upstream returning mismatched attempt_id, provider_order_id, and provider_payment_id
    mismatched_results = [
        ProviderPaymentStatusResult(
            provider="sandbox",
            status="cancelled",
            attempt_id=uuid.uuid4(),
            provider_order_id=init["provider_order_id"],
            provider_payment_id="sbx_pay_rec_valid",
            captured_amount=None,
            captured_currency=None,
            failure_code="voided",
            failure_reason="Mismatched attempt",
        ),
        ProviderPaymentStatusResult(
            provider="sandbox",
            status="cancelled",
            attempt_id=att_id,
            provider_order_id="sbx_ord_wrong_rec",
            provider_payment_id="sbx_pay_rec_valid",
            captured_amount=None,
            captured_currency=None,
            failure_code="voided",
            failure_reason="Mismatched order",
        ),
        ProviderPaymentStatusResult(
            provider="sandbox",
            status="captured",
            attempt_id=att_id,
            provider_order_id=init["provider_order_id"],
            provider_payment_id="sbx_pay_wrong_rec",
            captured_amount=ctx["total_amount"],
            captured_currency=ctx["currency"],
            failure_code=None,
            failure_reason=None,
        ),
    ]

    for result_stub in mismatched_results:
        provider.set_payment_outcome(att_id, result_stub)
        bad_rec = isolated_client.post(
            f"/api/v1/orders/{ctx['order_id']}/payments/reconcile",
            headers={"Authorization": f"Bearer {ctx['buyer_token']}"},
        )
        assert bad_rec.status_code == 409

    db_session.expire_all()
    att_after = db_session.get(PaymentAttempt, att_id)
    order_after = db_session.get(Order, order_id)
    res_after = db_session.scalar(
        select(InventoryReservation).where(InventoryReservation.order_id == order_id)
    )
    diamond_after = db_session.get(Diamond, ctx["diamond_id"])

    assert att_after is not None and att_after.status == PaymentAttemptStatus.AUTHORIZED
    assert att_after.provider_order_id == init["provider_order_id"]
    assert att_after.provider_payment_id == "sbx_pay_rec_valid"
    assert order_after is not None
    assert order_after.order_status == OrderStatus.PENDING_PAYMENT
    assert order_after.payment_status == OrderPaymentStatus.AUTHORIZED
    assert res_after is not None and res_after.status == ReservationStatus.ACTIVE
    assert (
        diamond_after is not None
        and diamond_after.quantity_available == 2
        and diamond_after.quantity_reserved == 1
    )

    rec_audits = db_session.scalars(
        select(AuditLog).where(
            AuditLog.entity_id == order_id,
            AuditLog.action == "payment_reconciliation_identifier_mismatch",
        )
    ).all()
    assert len(rec_audits) == 3
