"""Stage 5.2.2 Step 3: Payment services, atomic webhook handling, refund recovery, and lifecycle integration tests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
import threading
import uuid

from fastapi import HTTPException
import pytest
from sqlalchemy import func, select, text

from app.core.config import Settings
from app.core.payments import (
    DisabledPaymentProvider,
    PaymentIntentRequest,
    PaymentIntentResponse,
    PaymentProviderError,
    ProviderPaymentStatusResult,
    ProviderRefundResult,
    RefundCreateRequest,
    SandboxPaymentProvider,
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
from app.models.user import User
from app.services.order_service import (
    cancel_unpaid_order,
    expire_stale_order_reservations,
)
import app.services.payment_service as payment_service_mod
from app.services.payment_service import (
    dispatch_pending_refund,
    initiate_order_payment,
    process_payment_webhook,
    reconcile_order_payment,
)
from tests.conftest import TestSessionLocal
from tests.test_enquiries_stage_5_1 import _create_published_diamond
from tests.test_orders_stage_5_2_1 import _shipping_payload
from tests.test_security_phase_d import (
    _create_admin_token,
    _register_and_login,
    _setup_approved_supplier,
)


def _test_payment_settings(**overrides) -> Settings:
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


def _setup_single_diamond_order(
    isolated_client,
    db_session,
    *,
    tag: str,
    quantity_available: int = 2,
    order_quantity: int = 1,
    payment_expires_delta: timedelta | None = None,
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
    create_resp = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {
                    "source_type": "catalogue",
                    "diamond_id": diamond_id,
                    "quantity": order_quantity,
                }
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": f"ord-key-{tag}-{uuid.uuid4()}",
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    order_id = uuid.UUID(create_resp.json()["id"])
    order_row = db_session.get(Order, order_id)
    assert order_row is not None

    if payment_expires_delta is not None:
        order_row.reservation_expires_at = datetime.now(UTC) + payment_expires_delta
        for res in db_session.scalars(
            select(InventoryReservation).where(InventoryReservation.order_id == order_id)
        ).all():
            res.expires_at = order_row.reservation_expires_at
        db_session.commit()

    buyer_user = db_session.get(User, uuid.UUID(buyer_user_dict["id"]))
    admin_user = db_session.scalar(
        select(User).where(User.email == f"adm_{tag}@khushi.in")
    )
    sup_user = db_session.scalar(
        select(User).where(User.email == f"sup_{tag}@khushi.in")
    )
    return {
        "order_id": order_id,
        "diamond_id": uuid.UUID(diamond_id),
        "total_amount": order_row.total_amount,
        "currency": order_row.currency,
        "buyer_user": buyer_user,
        "buyer_token": buyer_token,
        "admin_user": admin_user,
        "sup_user": sup_user,
    }


def _signed_webhook(
    provider: SandboxPaymentProvider, payload: dict
) -> tuple[bytes, dict[str, str]]:
    raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = provider.sign_webhook_payload(raw_body)
    return raw_body, headers


class _LockInspectingProviderProxy:
    """Wraps SandboxPaymentProvider to verify zero DB locks are held during external calls."""

    def __init__(self, inner: SandboxPaymentProvider, db_pid: int) -> None:
        self._inner = inner
        self._db_pid = db_pid
        self.observed_in_flight_locks: list[tuple[str, str, bool]] = []
        self.observed_attempt_status_in_db: str | None = None

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    @property
    def provider_name(self) -> str:
        return self._inner.provider_name

    @property
    def is_sandbox(self) -> bool:
        return self._inner.is_sandbox

    def create_payment_intent(
        self, req: PaymentIntentRequest
    ) -> PaymentIntentResponse:
        with TestSessionLocal() as probe:
            locks = probe.execute(
                text(
                    """
                    SELECT locktype, mode, granted
                    FROM pg_locks
                    WHERE pid = :pid
                      AND locktype IN ('tuple', 'advisory', 'transactionid')
                    """
                ),
                {"pid": self._db_pid},
            ).fetchall()
            self.observed_in_flight_locks = [
                (row[0], row[1], bool(row[2])) for row in locks
            ]
            attempt_row = probe.get(PaymentAttempt, req.attempt_id)
            assert attempt_row is not None
            self.observed_attempt_status_in_db = attempt_row.status.value
        return self._inner.create_payment_intent(req)


def test_initiate_payment_two_phase_no_locks_idempotency_and_failure_retry(
    isolated_client, db_session
):
    """Phase B provider calls run without DB locks; idempotency and post-failure retries behave cleanly."""
    ctx = _setup_single_diamond_order(isolated_client, db_session, tag="init1")
    settings = _test_payment_settings()
    provider = SandboxPaymentProvider(settings=settings)

    backend_pid = db_session.execute(text("SELECT pg_backend_pid()")).scalar_one()
    proxy = _LockInspectingProviderProxy(provider, db_pid=backend_pid)

    idem_key = f"pay-init-{uuid.uuid4()}"
    attempt, created = initiate_order_payment(
        db_session,
        order_id=ctx["order_id"],
        buyer_user=ctx["buyer_user"],
        raw_idempotency_key=idem_key,
        provider=proxy,
        settings=settings,
    )
    assert created is True
    assert proxy.observed_attempt_status_in_db == PaymentAttemptStatus.INITIATED.value
    assert proxy.observed_in_flight_locks == []
    assert attempt.status == PaymentAttemptStatus.PENDING_CUSTOMER_ACTION
    assert attempt.provider == "sandbox"
    assert attempt.provider_order_id is not None

    # Idempotent replay with same key returns existing attempt without calling provider again
    replay, replay_created = initiate_order_payment(
        db_session,
        order_id=ctx["order_id"],
        buyer_user=ctx["buyer_user"],
        raw_idempotency_key=idem_key,
        provider=provider,
        settings=settings,
    )
    assert replay_created is False
    assert replay.id == attempt.id

    # Same key with altered persisted fingerprint -> 409 conflict
    stored = db_session.get(PaymentAttempt, attempt.id)
    original_fp = stored.request_fingerprint
    stored.request_fingerprint = "tampered_" + original_fp[:55]
    db_session.commit()
    with pytest.raises(HTTPException) as fp_exc:
        initiate_order_payment(
            db_session,
            order_id=ctx["order_id"],
            buyer_user=ctx["buyer_user"],
            raw_idempotency_key=idem_key,
            provider=provider,
            settings=settings,
        )
    assert fp_exc.value.status_code == 409
    stored = db_session.get(PaymentAttempt, attempt.id)
    stored.request_fingerprint = original_fp
    db_session.commit()

    # Different idempotency key while PENDING_CUSTOMER_ACTION is active -> 409 single in-flight guard
    with pytest.raises(HTTPException) as inflight_exc:
        initiate_order_payment(
            db_session,
            order_id=ctx["order_id"],
            buyer_user=ctx["buyer_user"],
            raw_idempotency_key=f"pay-init-second-{uuid.uuid4()}",
            provider=provider,
            settings=settings,
        )
    assert inflight_exc.value.status_code == 409

    # Supplier or unrelated user cannot initiate payment for this order -> 403
    with pytest.raises(HTTPException) as auth_exc:
        initiate_order_payment(
            db_session,
            order_id=ctx["order_id"],
            buyer_user=ctx["sup_user"],
            raw_idempotency_key=f"pay-init-sup-{uuid.uuid4()}",
            provider=provider,
            settings=settings,
        )
    assert auth_exc.value.status_code == 403

    # Verified payment.failed webhook transitions attempt to FAILED and allows clean retry
    raw_body, headers = _signed_webhook(
        provider,
        {
            "event_id": f"evt_fail_{uuid.uuid4()}",
            "event_type": "payment.failed",
            "attempt_id": str(attempt.id),
            "provider_order_id": attempt.provider_order_id,
            "provider_payment_id": "sbx_pay_fail_1",
            "failure_code": "card_declined",
            "failure_reason": "Insufficient funds",
        },
    )
    event, outcome = process_payment_webhook(
        db_session,
        raw_body=raw_body,
        headers=headers,
        provider=provider,
        settings=settings,
    )
    assert outcome == "processed"
    assert event.processing_status == PaymentWebhookProcessingStatus.PROCESSED

    attempt_after_fail = db_session.get(PaymentAttempt, attempt.id)
    assert attempt_after_fail.status == PaymentAttemptStatus.FAILED
    order_after_fail = db_session.get(Order, ctx["order_id"])
    assert order_after_fail.order_status == OrderStatus.PENDING_PAYMENT
    assert order_after_fail.payment_status == OrderPaymentStatus.FAILED

    retry_attempt, retry_created = initiate_order_payment(
        db_session,
        order_id=ctx["order_id"],
        buyer_user=ctx["buyer_user"],
        raw_idempotency_key=f"pay-retry-{uuid.uuid4()}",
        provider=provider,
        settings=settings,
    )
    assert retry_created is True
    assert retry_attempt.id != attempt.id
    assert retry_attempt.status == PaymentAttemptStatus.PENDING_CUSTOMER_ACTION


def test_mandatory_correction_1_authorized_attempt_blocks_supersession_cancel_and_expiry(
    isolated_client, db_session
):
    """Authorized attempt cannot be superseded by a new attempt, cancelled by buyer, or expired."""
    ctx = _setup_single_diamond_order(
        isolated_client,
        db_session,
        tag="auth1",
        payment_expires_delta=timedelta(minutes=15),
    )
    settings = _test_payment_settings()
    provider = SandboxPaymentProvider(settings=settings)

    attempt, _ = initiate_order_payment(
        db_session,
        order_id=ctx["order_id"],
        buyer_user=ctx["buyer_user"],
        raw_idempotency_key=f"pay-auth-{uuid.uuid4()}",
        provider=provider,
        settings=settings,
    )

    raw_body, headers = _signed_webhook(
        provider,
        {
            "event_id": f"evt_auth_{uuid.uuid4()}",
            "event_type": "payment.authorized",
            "attempt_id": str(attempt.id),
            "provider_order_id": attempt.provider_order_id,
            "provider_payment_id": "sbx_pay_auth_1",
        },
    )
    _, outcome = process_payment_webhook(
        db_session,
        raw_body=raw_body,
        headers=headers,
        provider=provider,
        settings=settings,
    )
    assert outcome == "processed"
    db_session.expire_all()
    assert (
        db_session.get(PaymentAttempt, attempt.id).status
        == PaymentAttemptStatus.AUTHORIZED
    )
    assert (
        db_session.get(Order, ctx["order_id"]).payment_status
        == OrderPaymentStatus.AUTHORIZED
    )

    # Cannot create replacement attempt while AUTHORIZED is in flight
    with pytest.raises(HTTPException) as sup_exc:
        initiate_order_payment(
            db_session,
            order_id=ctx["order_id"],
            buyer_user=ctx["buyer_user"],
            raw_idempotency_key=f"pay-auth-sup-{uuid.uuid4()}",
            provider=provider,
            settings=settings,
        )
    assert sup_exc.value.status_code == 409

    # Buyer cancel must fail with 409 rather than abandoning an authorized hold
    with pytest.raises(HTTPException) as cancel_exc:
        cancel_unpaid_order(
            db_session,
            order_id=ctx["order_id"],
            buyer_user=ctx["buyer_user"],
            reason="Attempted cancel while authorized",
        )
    assert cancel_exc.value.status_code == 409

    # Expiry sweep skips order with AUTHORIZED attempt
    order_row = db_session.get(Order, ctx["order_id"])
    order_row.reservation_expires_at = datetime.now(UTC) - timedelta(minutes=5)
    for res in db_session.scalars(
        select(InventoryReservation).where(
            InventoryReservation.order_id == ctx["order_id"]
        )
    ).all():
        res.expires_at = order_row.reservation_expires_at
    db_session.commit()

    expired_count = expire_stale_order_reservations(db_session, order_ids=[ctx["order_id"]])
    assert expired_count == 0
    db_session.expire_all()
    assert (
        db_session.get(Order, ctx["order_id"]).order_status
        == OrderStatus.PENDING_PAYMENT
    )
    assert (
        db_session.get(PaymentAttempt, attempt.id).status
        == PaymentAttemptStatus.AUTHORIZED
    )


def test_webhook_signature_allowlist_ignore_unmatched_and_atomic_rollback(
    isolated_client, db_session, monkeypatch
):
    """Webhook rejects bad signatures pre-DB, allowlists stored fields, and rolls back atomically on failure."""
    ctx = _setup_single_diamond_order(isolated_client, db_session, tag="wh1")
    settings = _test_payment_settings()
    provider = SandboxPaymentProvider(settings=settings)

    attempt, _ = initiate_order_payment(
        db_session,
        order_id=ctx["order_id"],
        buyer_user=ctx["buyer_user"],
        raw_idempotency_key=f"pay-wh-{uuid.uuid4()}",
        provider=provider,
        settings=settings,
    )

    # 1. Bad signature fails with 401 and inserts ZERO webhook events
    bad_body = json.dumps(
        {"event_id": "evt_bad", "event_type": "payment.captured"}
    ).encode("utf-8")
    with pytest.raises(HTTPException) as sig_exc:
        process_payment_webhook(
            db_session,
            raw_body=bad_body,
            headers={"X-Khushi-Signature": "t=1700000000,v1=deadbeef"},
            provider=provider,
            settings=settings,
        )
    assert sig_exc.value.status_code == 401
    assert db_session.scalar(select(func.count()).select_from(PaymentWebhookEvent)) == 0

    # 2. Unsupported event type is recorded as IGNORED cleanly and allowlists payload
    ign_body, ign_headers = _signed_webhook(
        provider,
        {
            "event_id": f"evt_ign_{uuid.uuid4()}",
            "event_type": "charge.dispute.created",
            "attempt_id": str(attempt.id),
            "card_number": "4111111111111111",
            "unexpected_blob": {"secret": "leak"},
        },
    )
    ign_event, ign_status = process_payment_webhook(
        db_session,
        raw_body=ign_body,
        headers=ign_headers,
        provider=provider,
        settings=settings,
    )
    assert ign_status == "ignored"
    assert ign_event.processing_status == PaymentWebhookProcessingStatus.IGNORED
    assert set(ign_event.sanitized_payload.keys()) == {
        "provider",
        "provider_event_id",
        "event_type",
        "attempt_id",
        "provider_order_id",
        "provider_payment_id",
        "provider_refund_id",
        "amount",
        "currency",
        "failure_code",
        "failure_reason",
        "occurred_at",
    }
    assert "unexpected_blob" not in ign_event.sanitized_payload
    assert "card_number" not in json.dumps(ign_event.sanitized_payload)

    # 3. Unmatched target attempt is recorded as UNMATCHED + AuditLog
    unm_body, unm_headers = _signed_webhook(
        provider,
        {
            "event_id": f"evt_unm_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": str(uuid.uuid4()),
            "provider_order_id": "sbx_ord_does_not_exist",
            "provider_payment_id": "sbx_pay_unmatched",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )
    unm_event, unm_status = process_payment_webhook(
        db_session,
        raw_body=unm_body,
        headers=unm_headers,
        provider=provider,
        settings=settings,
    )
    assert unm_status == "unmatched"
    assert unm_event.processing_status == PaymentWebhookProcessingStatus.UNMATCHED
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.action == "payment_webhook_unmatched")
        )
        >= 1
    )

    # 4. Mid-transaction error rolls back BOTH PaymentWebhookEvent and business mutations so retry works!
    cap_event_id = f"evt_rollback_{uuid.uuid4()}"
    cap_body, cap_headers = _signed_webhook(
        provider,
        {
            "event_id": cap_event_id,
            "event_type": "payment.captured",
            "attempt_id": str(attempt.id),
            "provider_order_id": attempt.provider_order_id,
            "provider_payment_id": "sbx_pay_rollback_1",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )

    def _boom(*args, **kwargs):
        raise RuntimeError("simulated mid-transaction failure after capture mutation")

    monkeypatch.setattr(payment_service_mod, "record_audit_event", _boom)
    with pytest.raises(RuntimeError, match="simulated mid-transaction failure"):
        process_payment_webhook(
            db_session,
            raw_body=cap_body,
            headers=cap_headers,
            provider=provider,
            settings=settings,
        )
    monkeypatch.undo()

    db_session.expire_all()
    assert (
        db_session.scalar(
            select(PaymentWebhookEvent).where(
                PaymentWebhookEvent.provider_event_id == cap_event_id
            )
        )
        is None
    )
    diamond_mid = db_session.get(Diamond, ctx["diamond_id"])
    assert diamond_mid.quantity_available == 2
    assert diamond_mid.quantity_reserved == 1
    assert (
        db_session.get(Order, ctx["order_id"]).order_status
        == OrderStatus.PENDING_PAYMENT
    )

    # Retrying exact same webhook succeeds cleanly after rollback
    cap_event, cap_status = process_payment_webhook(
        db_session,
        raw_body=cap_body,
        headers=cap_headers,
        provider=provider,
        settings=settings,
    )
    assert cap_status == "processed"
    assert cap_event.processing_status == PaymentWebhookProcessingStatus.PROCESSED
    db_session.expire_all()
    assert db_session.get(Order, ctx["order_id"]).order_status == OrderStatus.CONFIRMED


def test_valid_capture_last_unit_sellout_and_concurrent_duplicate_webhooks(
    isolated_client, db_session
):
    """Concurrent identical capture webhooks serialize safely; last-unit capture sells out cleanly."""
    ctx = _setup_single_diamond_order(
        isolated_client,
        db_session,
        tag="capdup",
        quantity_available=1,
        order_quantity=1,
    )
    settings = _test_payment_settings()
    provider = SandboxPaymentProvider(settings=settings)

    attempt, _ = initiate_order_payment(
        db_session,
        order_id=ctx["order_id"],
        buyer_user=ctx["buyer_user"],
        raw_idempotency_key=f"pay-cap-{uuid.uuid4()}",
        provider=provider,
        settings=settings,
    )

    raw_body, headers = _signed_webhook(
        provider,
        {
            "event_id": f"evt_cap_conc_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": str(attempt.id),
            "provider_order_id": attempt.provider_order_id,
            "provider_payment_id": "sbx_pay_conc_1",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )

    barrier = threading.Barrier(2)

    def _deliver():
        with TestSessionLocal() as session:
            barrier.wait(timeout=10)
            _, outcome = process_payment_webhook(
                session,
                raw_body=raw_body,
                headers=headers,
                provider=provider,
                settings=settings,
            )
            return outcome

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: _deliver(), range(2)))

    assert sorted(outcomes) == ["duplicate", "processed"]

    db_session.expire_all()
    diamond = db_session.get(Diamond, ctx["diamond_id"])
    assert diamond.quantity_available == 0
    assert diamond.quantity_reserved == 0
    assert diamond.is_available is False
    assert diamond.listing_status == DiamondListingStatus.PUBLISHED

    order_row = db_session.get(Order, ctx["order_id"])
    assert order_row.order_status == OrderStatus.CONFIRMED
    assert order_row.payment_status == OrderPaymentStatus.CAPTURED

    sup_orders = db_session.scalars(
        select(SupplierOrder).where(SupplierOrder.order_id == ctx["order_id"])
    ).all()
    assert len(sup_orders) == 1
    assert (
        sup_orders[0].fulfilment_status
        == SupplierFulfilmentStatus.AWAITING_CONFIRMATION
    )

    reservations = db_session.scalars(
        select(InventoryReservation).where(
            InventoryReservation.order_id == ctx["order_id"]
        )
    ).all()
    assert len(reservations) == 1
    assert reservations[0].status == ReservationStatus.CONSUMED


def test_late_capture_after_expiry_creates_and_dispatches_automatic_refund(
    isolated_client, db_session
):
    """Late capture on an already-expired order must NOT decrement quantity_available and auto-refunds."""
    ctx = _setup_single_diamond_order(
        isolated_client,
        db_session,
        tag="latecap",
        quantity_available=2,
        order_quantity=1,
    )
    settings = _test_payment_settings()
    provider = SandboxPaymentProvider(settings=settings)

    attempt, _ = initiate_order_payment(
        db_session,
        order_id=ctx["order_id"],
        buyer_user=ctx["buyer_user"],
        raw_idempotency_key=f"pay-late-{uuid.uuid4()}",
        provider=provider,
        settings=settings,
    )

    # Expire the reservation before payment completes
    order_row = db_session.get(Order, ctx["order_id"])
    order_row.reservation_expires_at = datetime.now(UTC) - timedelta(minutes=2)
    for res in db_session.scalars(
        select(InventoryReservation).where(
            InventoryReservation.order_id == ctx["order_id"]
        )
    ).all():
        res.expires_at = order_row.reservation_expires_at
    db_session.commit()

    assert expire_stale_order_reservations(db_session, order_ids=[ctx["order_id"]]) == 1
    db_session.expire_all()
    expired_order = db_session.get(Order, ctx["order_id"])
    assert expired_order.order_status == OrderStatus.CANCELLED
    assert expired_order.payment_status == OrderPaymentStatus.EXPIRED
    assert db_session.get(Diamond, ctx["diamond_id"]).quantity_reserved == 0

    # Deliver late verified capture webhook
    raw_body, headers = _signed_webhook(
        provider,
        {
            "event_id": f"evt_late_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": str(attempt.id),
            "provider_order_id": attempt.provider_order_id,
            "provider_payment_id": "sbx_pay_late_1",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )
    _, outcome = process_payment_webhook(
        db_session,
        raw_body=raw_body,
        headers=headers,
        provider=provider,
        settings=settings,
    )
    assert outcome == "processed"

    db_session.expire_all()
    diamond = db_session.get(Diamond, ctx["diamond_id"])
    assert diamond.quantity_available == 2
    assert diamond.quantity_reserved == 0

    order_after = db_session.get(Order, ctx["order_id"])
    assert order_after.payment_status == OrderPaymentStatus.REFUNDED
    assert order_after.order_status == OrderStatus.CANCELLED

    refund = db_session.scalar(
        select(PaymentRefund).where(PaymentRefund.payment_attempt_id == attempt.id)
    )
    assert refund is not None
    assert refund.status == PaymentRefundStatus.SUCCEEDED
    assert refund.reason == "late_capture_after_expiry"
    assert refund.amount == ctx["total_amount"]


def test_concurrent_cancel_vs_capture_webhook_race_serializes_stock_and_refund(
    isolated_client, db_session
):
    """Simultaneous buyer cancellation and capture webhook serialize safely under canonical locks."""
    ctx = _setup_single_diamond_order(
        isolated_client,
        db_session,
        tag="racecc",
        quantity_available=3,
        order_quantity=1,
    )
    settings = _test_payment_settings()
    provider = SandboxPaymentProvider(settings=settings)

    attempt, _ = initiate_order_payment(
        db_session,
        order_id=ctx["order_id"],
        buyer_user=ctx["buyer_user"],
        raw_idempotency_key=f"pay-race-{uuid.uuid4()}",
        provider=provider,
        settings=settings,
    )
    raw_body, headers = _signed_webhook(
        provider,
        {
            "event_id": f"evt_race_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": str(attempt.id),
            "provider_order_id": attempt.provider_order_id,
            "provider_payment_id": "sbx_pay_race_1",
            "amount": str(ctx["total_amount"]),
            "currency": ctx["currency"],
        },
    )

    barrier = threading.Barrier(2)

    def _run_cancel():
        with TestSessionLocal() as session:
            buyer = session.get(User, ctx["buyer_user"].id)
            barrier.wait(timeout=10)
            try:
                cancel_unpaid_order(
                    session,
                    order_id=ctx["order_id"],
                    buyer_user=buyer,
                    reason="Concurrent buyer cancellation",
                )
                return ("cancelled", 200)
            except HTTPException as exc:
                return ("rejected", exc.status_code)

    def _run_webhook():
        with TestSessionLocal() as session:
            barrier.wait(timeout=10)
            _, outcome = process_payment_webhook(
                session,
                raw_body=raw_body,
                headers=headers,
                provider=provider,
                settings=settings,
            )
            return outcome

    with ThreadPoolExecutor(max_workers=2) as pool:
        cancel_fut = pool.submit(_run_cancel)
        wh_fut = pool.submit(_run_webhook)
        cancel_res = cancel_fut.result()
        wh_res = wh_fut.result()

    assert wh_res == "processed"
    db_session.expire_all()
    diamond = db_session.get(Diamond, ctx["diamond_id"])
    order_row = db_session.get(Order, ctx["order_id"])

    if cancel_res == ("cancelled", 200):
        # Cancel committed first: late capture detected, stock intact, refund succeeded
        assert diamond.quantity_available == 3
        assert diamond.quantity_reserved == 0
        assert order_row.payment_status == OrderPaymentStatus.REFUNDED
        assert order_row.order_status == OrderStatus.CANCELLED
        refund = db_session.scalar(
            select(PaymentRefund).where(PaymentRefund.payment_attempt_id == attempt.id)
        )
        assert refund is not None and refund.status == PaymentRefundStatus.SUCCEEDED
    else:
        # Capture committed first: cancel rejected with 409, stock decremented once
        assert cancel_res == ("rejected", 409)
        assert diamond.quantity_available == 2
        assert diamond.quantity_reserved == 0
        assert order_row.order_status == OrderStatus.CONFIRMED
        assert order_row.payment_status == OrderPaymentStatus.CAPTURED


def test_amount_or_currency_mismatch_capture_anomaly_and_manual_refund_confirmation(
    isolated_client, db_session
):
    """Amount/currency mismatch marks CAPTURE_ANOMALY / CAPTURE_MISMATCH and blocks refund until admin confirms."""
    ctx = _setup_single_diamond_order(
        isolated_client,
        db_session,
        tag="mismatch1",
        quantity_available=2,
        order_quantity=1,
    )
    settings = _test_payment_settings()
    provider = SandboxPaymentProvider(settings=settings)

    attempt, _ = initiate_order_payment(
        db_session,
        order_id=ctx["order_id"],
        buyer_user=ctx["buyer_user"],
        raw_idempotency_key=f"pay-mm-{uuid.uuid4()}",
        provider=provider,
        settings=settings,
    )

    mismatched_amount = ctx["total_amount"] - Decimal("10000.00")
    raw_body, headers = _signed_webhook(
        provider,
        {
            "event_id": f"evt_mm_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": str(attempt.id),
            "provider_order_id": attempt.provider_order_id,
            "provider_payment_id": "sbx_pay_mm_1",
            "amount": str(mismatched_amount),
            "currency": "USD",
        },
    )
    _, outcome = process_payment_webhook(
        db_session,
        raw_body=raw_body,
        headers=headers,
        provider=provider,
        settings=settings,
    )
    assert outcome == "processed"

    db_session.expire_all()
    diamond = db_session.get(Diamond, ctx["diamond_id"])
    assert diamond.quantity_available == 2
    assert diamond.quantity_reserved == 0

    att_after = db_session.get(PaymentAttempt, attempt.id)
    assert att_after.status == PaymentAttemptStatus.CAPTURE_ANOMALY
    assert att_after.captured_amount == mismatched_amount
    assert att_after.captured_currency == "USD"

    order_after = db_session.get(Order, ctx["order_id"])
    assert order_after.order_status == OrderStatus.REQUIRES_REFUND
    assert order_after.payment_status == OrderPaymentStatus.CAPTURE_MISMATCH

    refund = db_session.scalar(
        select(PaymentRefund).where(PaymentRefund.payment_attempt_id == attempt.id)
    )
    assert refund is not None
    assert refund.status == PaymentRefundStatus.REQUIRES_MANUAL_INTERVENTION
    assert refund.amount == mismatched_amount
    assert refund.currency == "USD"

    # Cannot dispatch anomaly refund without explicit admin confirmation
    with pytest.raises(HTTPException) as unconfirmed_exc:
        dispatch_pending_refund(
            db_session,
            refund_id=refund.id,
            provider=provider,
            settings=settings,
            actor_user_id=ctx["admin_user"].id,
            confirm_anomaly_refund=False,
        )
    assert unconfirmed_exc.value.status_code == 409

    # Confirming anomaly refund dispatches actual captured amount/currency cleanly
    confirmed_refund = dispatch_pending_refund(
        db_session,
        refund_id=refund.id,
        provider=provider,
        settings=settings,
        actor_user_id=ctx["admin_user"].id,
        confirm_anomaly_refund=True,
    )
    assert confirmed_refund.status == PaymentRefundStatus.SUCCEEDED
    db_session.expire_all()
    order_final = db_session.get(Order, ctx["order_id"])
    assert order_final.payment_status == OrderPaymentStatus.REFUNDED
    assert order_final.order_status == OrderStatus.CANCELLED


def test_refund_lease_conflict_timeout_and_crash_after_provider_succeeds_recovery(
    isolated_client, db_session
):
    """Active dispatch leases block concurrent retries; timeout recovery checks provider status before re-issuing."""
    ctx = _setup_single_diamond_order(
        isolated_client,
        db_session,
        tag="refrec",
        quantity_available=2,
        order_quantity=1,
    )
    settings = _test_payment_settings()
    provider = SandboxPaymentProvider(settings=settings)

    attempt, _ = initiate_order_payment(
        db_session,
        order_id=ctx["order_id"],
        buyer_user=ctx["buyer_user"],
        raw_idempotency_key=f"pay-ref-{uuid.uuid4()}",
        provider=provider,
        settings=settings,
    )

    mismatched_amount = ctx["total_amount"] - Decimal("5000.00")
    raw_body, headers = _signed_webhook(
        provider,
        {
            "event_id": f"evt_ref_mm_{uuid.uuid4()}",
            "event_type": "payment.captured",
            "attempt_id": str(attempt.id),
            "provider_order_id": attempt.provider_order_id,
            "provider_payment_id": "sbx_pay_refrec_1",
            "amount": str(mismatched_amount),
            "currency": ctx["currency"],
        },
    )
    process_payment_webhook(
        db_session,
        raw_body=raw_body,
        headers=headers,
        provider=provider,
        settings=settings,
    )

    refund = db_session.scalar(
        select(PaymentRefund).where(PaymentRefund.payment_attempt_id == attempt.id)
    )
    assert refund is not None
    original_idem_key = refund.idempotency_key

    # Move refund to PENDING so dispatch can proceed
    refund.status = PaymentRefundStatus.PENDING
    db_session.commit()

    # 1. Program gateway timeout on create_refund -> marks FAILED & retains immutable idempotency_key
    provider.set_refund_outcome(
        original_idem_key,
        PaymentProviderError(
            code="gateway_timeout",
            message="Simulated upstream timeout",
            retryable=True,
        ),
    )
    failed_refund = dispatch_pending_refund(
        db_session,
        refund_id=refund.id,
        provider=provider,
        settings=settings,
        actor_user_id=ctx["admin_user"].id,
    )
    assert failed_refund.status == PaymentRefundStatus.FAILED
    assert failed_refund.attempt_count == 1
    assert failed_refund.idempotency_key == original_idem_key

    # 2. Active lease held by another worker -> concurrent dispatch rejected with 409
    failed_refund.status = PaymentRefundStatus.PROCESSING
    failed_refund.last_dispatched_at = datetime.now(UTC)
    db_session.commit()

    with pytest.raises(HTTPException) as lease_exc:
        dispatch_pending_refund(
            db_session,
            refund_id=refund.id,
            provider=provider,
            settings=settings,
            actor_user_id=ctx["admin_user"].id,
        )
    assert lease_exc.value.status_code == 409

    # 3. Simulate crash right after provider succeeded: provider has succeeded state, DB still FAILED
    failed_refund.status = PaymentRefundStatus.FAILED
    failed_refund.last_dispatched_at = None
    db_session.commit()

    pre_created = provider.create_refund(
        RefundCreateRequest(
            refund_id=refund.id,
            payment_attempt_id=attempt.id,
            provider_payment_id="sbx_pay_refrec_1",
            amount=mismatched_amount,
            currency=ctx["currency"],
            idempotency_key=original_idem_key,
            reason=refund.reason,
        )
    )
    assert pre_created.status == "succeeded"

    # Spy create_refund to prove retry reconciles via fetch_refund_status without calling create_refund again
    create_calls: list[str] = []

    class _NoDuplicateCreateProvider:
        def __getattr__(self, name: str):
            return getattr(provider, name)

        @property
        def provider_name(self) -> str:
            return provider.provider_name

        @property
        def is_sandbox(self) -> bool:
            return provider.is_sandbox

        def create_refund(self, req: RefundCreateRequest) -> ProviderRefundResult:
            create_calls.append(req.idempotency_key)
            return provider.create_refund(req)

    recovered = dispatch_pending_refund(
        db_session,
        refund_id=refund.id,
        provider=_NoDuplicateCreateProvider(),
        settings=settings,
        actor_user_id=ctx["admin_user"].id,
    )
    assert create_calls == []
    assert recovered.status == PaymentRefundStatus.SUCCEEDED
    assert recovered.provider_refund_id == pre_created.provider_refund_id


def test_reconcile_order_payment_phase_c_recovery_access_control_and_production_disabled(
    isolated_client, db_session
):
    """Reconciliation recovers INITIATED crash using provider status outside DB locks and enforces auth/prod guards."""
    ctx = _setup_single_diamond_order(
        isolated_client,
        db_session,
        tag="recon1",
        quantity_available=2,
        order_quantity=1,
    )
    settings = _test_payment_settings()
    provider = SandboxPaymentProvider(settings=settings)

    attempt, _ = initiate_order_payment(
        db_session,
        order_id=ctx["order_id"],
        buyer_user=ctx["buyer_user"],
        raw_idempotency_key=f"pay-recon-{uuid.uuid4()}",
        provider=provider,
        settings=settings,
    )

    # Simulate Phase C crash leaving attempt in INITIATED with NULL provider_order_id
    att_row = db_session.get(PaymentAttempt, attempt.id)
    att_row.status = PaymentAttemptStatus.INITIATED
    att_row.provider_order_id = None
    db_session.commit()

    # Program provider status as captured
    provider.set_payment_outcome(
        attempt.id,
        ProviderPaymentStatusResult(
            provider="sandbox",
            status="captured",
            attempt_id=attempt.id,
            provider_order_id=attempt.provider_order_id,
            provider_payment_id="sbx_pay_recon_1",
            captured_amount=ctx["total_amount"],
            captured_currency=ctx["currency"],
            failure_code=None,
            failure_reason=None,
        ),
    )

    # Unrelated supplier is forbidden from reconciling -> 403
    with pytest.raises(HTTPException) as auth_exc:
        reconcile_order_payment(
            db_session,
            order_id=ctx["order_id"],
            actor_user=ctx["sup_user"],
            provider=provider,
            settings=settings,
        )
    assert auth_exc.value.status_code == 403

    order_out, att_out = reconcile_order_payment(
        db_session,
        order_id=ctx["order_id"],
        actor_user=ctx["buyer_user"],
        provider=provider,
        settings=settings,
    )
    assert order_out.order_status == OrderStatus.CONFIRMED
    assert order_out.payment_status == OrderPaymentStatus.CAPTURED
    assert att_out.status == PaymentAttemptStatus.CAPTURED
    assert att_out.provider_payment_id == "sbx_pay_recon_1"

    db_session.expire_all()
    diamond = db_session.get(Diamond, ctx["diamond_id"])
    assert diamond.quantity_available == 1
    assert diamond.quantity_reserved == 0

    # Production settings fail closed with 503
    prod_settings = Settings(
        _env_file=None,
        APP_ENV="production",
        DATABASE_URL="postgresql+psycopg://user:pass@db:5432/khushi_prod",
        CORS_ORIGINS="https://exchange.khushi.in",
        JWT_SECRET_KEY="x9K#mP2$vL8@nQ4!wR7^tY1&zB5*cF3%hJ6",
        S3_BUCKET_NAME="khushi-prod-private-docs",
    )
    disabled = DisabledPaymentProvider()
    for call in (
        lambda: initiate_order_payment(
            db_session,
            order_id=ctx["order_id"],
            buyer_user=ctx["buyer_user"],
            raw_idempotency_key=f"pay-prod-{uuid.uuid4()}",
            provider=disabled,
            settings=prod_settings,
        ),
        lambda: process_payment_webhook(
            db_session,
            raw_body=b"{}",
            headers={},
            provider=disabled,
            settings=prod_settings,
        ),
        lambda: reconcile_order_payment(
            db_session,
            order_id=ctx["order_id"],
            actor_user=ctx["admin_user"],
            provider=disabled,
            settings=prod_settings,
        ),
    ):
        with pytest.raises(HTTPException) as prod_exc:
            call()
        assert prod_exc.value.status_code == 503


def test_cancel_and_expiry_transition_unfinished_payment_attempts(
    isolated_client, db_session
):
    """Order cancellation and expiry cleanly transition unfinished attempts so stale in-flight holds close."""
    ctx_cancel = _setup_single_diamond_order(
        isolated_client, db_session, tag="cancatt"
    )
    ctx_expire = _setup_single_diamond_order(
        isolated_client, db_session, tag="expatt"
    )
    settings = _test_payment_settings()
    provider = SandboxPaymentProvider(settings=settings)

    att_cancel, _ = initiate_order_payment(
        db_session,
        order_id=ctx_cancel["order_id"],
        buyer_user=ctx_cancel["buyer_user"],
        raw_idempotency_key=f"pay-canc-{uuid.uuid4()}",
        provider=provider,
        settings=settings,
    )
    # Leave att_cancel in INITIATED as well as testing PENDING_CUSTOMER_ACTION on exp_att
    att_cancel_row = db_session.get(PaymentAttempt, att_cancel.id)
    att_cancel_row.status = PaymentAttemptStatus.INITIATED
    db_session.commit()

    cancel_unpaid_order(
        db_session,
        order_id=ctx_cancel["order_id"],
        buyer_user=ctx_cancel["buyer_user"],
        reason="Buyer cancelled",
    )
    db_session.expire_all()
    assert (
        db_session.get(PaymentAttempt, att_cancel.id).status
        == PaymentAttemptStatus.CANCELLED
    )
    assert (
        db_session.get(Order, ctx_cancel["order_id"]).order_status
        == OrderStatus.CANCELLED
    )

    att_expire, _ = initiate_order_payment(
        db_session,
        order_id=ctx_expire["order_id"],
        buyer_user=ctx_expire["buyer_user"],
        raw_idempotency_key=f"pay-exp-{uuid.uuid4()}",
        provider=provider,
        settings=settings,
    )
    exp_order = db_session.get(Order, ctx_expire["order_id"])
    exp_order.reservation_expires_at = datetime.now(UTC) - timedelta(minutes=5)
    for res in db_session.scalars(
        select(InventoryReservation).where(
            InventoryReservation.order_id == ctx_expire["order_id"]
        )
    ).all():
        res.expires_at = exp_order.reservation_expires_at
    db_session.commit()

    assert (
        expire_stale_order_reservations(db_session, order_ids=[ctx_expire["order_id"]])
        == 1
    )
    db_session.expire_all()
    assert (
        db_session.get(PaymentAttempt, att_expire.id).status
        == PaymentAttemptStatus.EXPIRED
    )
    exp_order_after = db_session.get(Order, ctx_expire["order_id"])
    assert exp_order_after.order_status == OrderStatus.CANCELLED
    assert exp_order_after.payment_status == OrderPaymentStatus.EXPIRED
