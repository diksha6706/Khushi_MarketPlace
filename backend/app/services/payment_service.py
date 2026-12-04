"""Stage 5.2.2 Step 3: Payment initiation, atomic webhook capture/anomalies, refund recovery, and reconciliation."""

from datetime import UTC, datetime
from decimal import Decimal
import hashlib
import json
import logging
import math
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.payments import (
    PaymentIntentRequest,
    PaymentProvider,
    PaymentProviderDisabledError,
    PaymentProviderError,
    ProviderPaymentStatusResult,
    ProviderRefundResult,
    RefundCreateRequest,
    VerifiedWebhookEvent,
    WebhookSignatureError,
)
from app.models.diamond import Diamond, DiamondListingStatus
from app.models.order import (
    InventoryReservation,
    Order,
    OrderItem,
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
from app.models.user import PlatformRole, User
from app.schemas.payment import (
    AdminOrderPaymentDetailOut,
    AdminPaymentAttemptOut,
    AdminPaymentRefundListResponse,
    AdminPaymentRefundOut,
    AdminPaymentWebhookEventOut,
    BuyerOrderPaymentStatusOut,
    BuyerPaymentAttemptOut,
    BuyerPaymentRefundOut,
)
from app.services import finance_service, notification_service
from app.services.audit_service import record_audit_event
from app.services.enquiry_service import _ensure_utc, _require_customer_role
from app.services.order_service import (
    _validate_idempotency_key,
    _verify_order_buyer_access,
    expire_stale_order_reservations,
)

logger = logging.getLogger("khushi.payments")

REFUND_DISPATCH_LEASE_SECONDS = 60

_SUPPORTED_WEBHOOK_EVENT_TYPES = {
    "payment.authorized",
    "payment.captured",
    "payment.failed",
    "payment.cancelled",
    "payment.voided",
    "refund.processed",
    "refund.failed",
}

_PAYMENT_LIFECYCLE_EVENT_TYPES = {
    "payment.authorized",
    "payment.captured",
    "payment.failed",
    "payment.cancelled",
    "payment.voided",
}

_PROTECTED_ATTEMPT_STATUSES = {
    PaymentAttemptStatus.CAPTURED,
    PaymentAttemptStatus.CAPTURE_ANOMALY,
    PaymentAttemptStatus.AUTHORIZED,
    PaymentAttemptStatus.INITIATED,
    PaymentAttemptStatus.PENDING_CUSTOMER_ACTION,
}


def _has_other_protected_attempt(
    locked_attempts: list[PaymentAttempt], *, exclude_attempt_id: uuid.UUID
) -> bool:
    """Return True if another attempt on the order is active, authorized, or captured."""
    return any(
        a.id != exclude_attempt_id and a.status in _PROTECTED_ATTEMPT_STATUSES
        for a in locked_attempts
    )


def _find_attempt_identifier_conflict(
    db: Session,
    *,
    provider_name: str,
    locked_attempt: PaymentAttempt,
    supplied_attempt_id: uuid.UUID | None,
    supplied_provider_order_id: str | None,
    supplied_provider_payment_id: str | None,
) -> str | None:
    """Verify supplied attempt/provider IDs consistently belong to locked_attempt."""
    if locked_attempt.provider != provider_name:
        return "provider_mismatch"
    if supplied_attempt_id is not None and locked_attempt.id != supplied_attempt_id:
        return "attempt_id_mismatch"
    if supplied_provider_order_id:
        if (
            locked_attempt.provider_order_id is not None
            and locked_attempt.provider_order_id != supplied_provider_order_id
        ):
            return "provider_order_id_mismatch"
        if locked_attempt.provider_order_id is None:
            conflicting_attempt_id = db.scalar(
                select(PaymentAttempt.id).where(
                    PaymentAttempt.provider == provider_name,
                    PaymentAttempt.provider_order_id == supplied_provider_order_id,
                    PaymentAttempt.id != locked_attempt.id,
                )
            )
            if conflicting_attempt_id is not None:
                return "provider_order_id_belongs_to_another_attempt"
    if supplied_provider_payment_id:
        if (
            locked_attempt.provider_payment_id is not None
            and locked_attempt.provider_payment_id != supplied_provider_payment_id
        ):
            return "provider_payment_id_mismatch"
        if locked_attempt.provider_payment_id is None:
            conflicting_attempt_id = db.scalar(
                select(PaymentAttempt.id).where(
                    PaymentAttempt.provider == provider_name,
                    PaymentAttempt.provider_payment_id == supplied_provider_payment_id,
                    PaymentAttempt.id != locked_attempt.id,
                )
            )
            if conflicting_attempt_id is not None:
                return "provider_payment_id_belongs_to_another_attempt"
    return None


def _acquire_payment_idempotency_advisory_lock(
    db: Session,
    *,
    order_id: uuid.UUID,
    idempotency_key: str,
) -> None:
    """Acquire Lock #0 for payment initiation serialization on (order_id, idempotency_key)."""
    digest = hashlib.sha256(
        f"pay_idemp:{order_id}:{idempotency_key}".encode("utf-8")
    ).digest()
    key_high = int.from_bytes(digest[0:4], "big", signed=True)
    key_low = int.from_bytes(digest[4:8], "big", signed=True)
    db.execute(
        text("SELECT pg_advisory_xact_lock(:key_high, :key_low)"),
        {"key_high": key_high, "key_low": key_low},
    )


def _compute_payment_request_fingerprint(
    *,
    order_id: uuid.UUID,
    buyer_user_id: uuid.UUID,
    provider_name: str,
) -> str:
    canonical = {
        "order_id": str(order_id),
        "buyer_user_id": str(buyer_user_id),
        "provider": provider_name,
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _allowlisted_webhook_payload(verified: VerifiedWebhookEvent) -> dict:
    """Persist strictly allowlisted normalized fields only (never arbitrary raw payloads)."""
    return {
        "provider": verified.provider,
        "provider_event_id": verified.provider_event_id,
        "event_type": verified.event_type,
        "attempt_id": str(verified.attempt_id) if verified.attempt_id else None,
        "provider_order_id": verified.provider_order_id,
        "provider_payment_id": verified.provider_payment_id,
        "provider_refund_id": verified.provider_refund_id,
        "amount": str(verified.captured_amount)
        if verified.captured_amount is not None
        else None,
        "currency": verified.captured_currency,
        "failure_code": verified.failure_code,
        "failure_reason": verified.failure_reason,
        "occurred_at": verified.occurred_at.isoformat(),
    }


def _ensure_payments_enabled(
    *, provider: PaymentProvider, settings: Settings
) -> None:
    if (
        settings.APP_ENV.strip().lower() == "production"
        or provider.provider_name == "disabled"
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Online payments are currently disabled in this environment.",
        )


_MAX_NUMERIC_14_2 = Decimal("999999999999.99")


def _validate_monetary_decimal_or_422(
    value: Decimal | None, *, field_name: str = "amount"
) -> Decimal | None:
    """Defensively validate provider/webhook monetary amounts before any ORM persistence."""
    if value is None:
        return None
    if not isinstance(value, Decimal) or not value.is_finite():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid {field_name}: must be a finite decimal number.",
        )
    if value <= Decimal("0.00"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid {field_name}: must be greater than zero.",
        )
    if value > _MAX_NUMERIC_14_2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid {field_name}: exceeds supported monetary bounds.",
        )
    exponent = value.normalize().as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid {field_name}: supports at most 2 decimal places.",
        )
    return value.quantize(Decimal("0.01"))


def _acquire_canonical_order_locks(
    db: Session, *, order_id: uuid.UUID
) -> tuple[
    dict[uuid.UUID, Diamond],
    Order,
    list[SupplierOrder],
    list[InventoryReservation],
    list[PaymentAttempt],
    list[PaymentRefund],
]:
    """Acquire locks strictly in canonical global order:
    Diamond (id ASC) -> Order -> SupplierOrder (id ASC) -> InventoryReservation (id ASC) -> PaymentAttempt (id ASC) -> PaymentRefund (id ASC).
    """
    diamond_ids = sorted(
        {
            did
            for did in db.scalars(
                select(OrderItem.diamond_id).where(OrderItem.order_id == order_id)
            ).all()
        }
    )
    locked_diamonds: dict[uuid.UUID, Diamond] = {}
    if diamond_ids:
        for d in db.scalars(
            select(Diamond)
            .where(Diamond.id.in_(diamond_ids))
            .order_by(Diamond.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all():
            locked_diamonds[d.id] = d

    locked_order = db.scalar(
        select(Order)
        .where(Order.id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        )

    locked_subs = list(
        db.scalars(
            select(SupplierOrder)
            .where(SupplierOrder.order_id == locked_order.id)
            .order_by(SupplierOrder.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )
    locked_reservations = list(
        db.scalars(
            select(InventoryReservation)
            .where(InventoryReservation.order_id == locked_order.id)
            .order_by(InventoryReservation.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )
    locked_attempts = list(
        db.scalars(
            select(PaymentAttempt)
            .where(PaymentAttempt.order_id == locked_order.id)
            .order_by(PaymentAttempt.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )
    locked_refunds = list(
        db.scalars(
            select(PaymentRefund)
            .where(PaymentRefund.order_id == locked_order.id)
            .order_by(PaymentRefund.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )
    return (
        locked_diamonds,
        locked_order,
        locked_subs,
        locked_reservations,
        locked_attempts,
        locked_refunds,
    )


def initiate_order_payment(
    db: Session,
    *,
    order_id: uuid.UUID,
    buyer_user: User,
    raw_idempotency_key: str,
    provider: PaymentProvider,
    settings: Settings,
    ip_address: str | None = None,
) -> tuple[PaymentAttempt, bool]:
    """Two-phase non-locking payment initiation with mandatory authorized-attempt protection."""
    _ensure_payments_enabled(provider=provider, settings=settings)
    _require_customer_role(buyer_user)
    idempotency_key = _validate_idempotency_key(raw_idempotency_key)
    fingerprint = _compute_payment_request_fingerprint(
        order_id=order_id,
        buyer_user_id=buyer_user.id,
        provider_name=provider.provider_name,
    )

    # Lock #0: serialize same (order_id, idempotency_key) retries before DB mutations.
    _acquire_payment_idempotency_advisory_lock(
        db, order_id=order_id, idempotency_key=idempotency_key
    )

    # Phase A (Short DB Tx #1): Validate ownership/eligibility and reserve PaymentAttempt(INITIATED).
    order_pre = db.scalar(
        select(Order)
        .where(Order.id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if order_pre is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Order not found."
        )

    _verify_order_buyer_access(db, order=order_pre, user=buyer_user)

    existing_for_key = db.scalar(
        select(PaymentAttempt)
        .where(
            PaymentAttempt.order_id == order_pre.id,
            PaymentAttempt.idempotency_key == idempotency_key,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if existing_for_key is not None:
        if existing_for_key.request_fingerprint != fingerprint:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key was already used for a different payment initiation request.",
            )
        if existing_for_key.status != PaymentAttemptStatus.INITIATED:
            # Release row locks immediately before returning replay (L1).
            db.commit()
            return existing_for_key, False

        # M1: Revalidate order eligibility and reservation TTL before retrying Phase B on INITIATED replay.
        now_replay = datetime.now(UTC)
        if (
            order_pre.order_status == OrderStatus.PENDING_PAYMENT
            and _ensure_utc(order_pre.reservation_expires_at) <= now_replay
        ):
            db.rollback()
            expire_stale_order_reservations(db, order_ids=[order_pre.id])
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Order reservation window has elapsed; please create a new order.",
            )
        if order_pre.order_status != OrderStatus.PENDING_PAYMENT:
            order_status_val = order_pre.order_status.value
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Order cannot initiate payment while status is '{order_status_val}'.",
            )
        if order_pre.payment_status not in {
            OrderPaymentStatus.UNPAID,
            OrderPaymentStatus.PAYMENT_PENDING,
            OrderPaymentStatus.FAILED,
        }:
            pay_status_val = order_pre.payment_status.value
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Order payment state '{pay_status_val}' cannot initiate a new payment.",
            )

        # Incomplete Phase C recovery for eligible INITIATED attempt: capture scalar params & release locks.
        attempt_id = existing_for_key.id
        order_number = order_pre.order_number
        amount = existing_for_key.amount
        currency = existing_for_key.currency
        db.commit()
    else:
        now = datetime.now(UTC)
        if (
            order_pre.order_status == OrderStatus.PENDING_PAYMENT
            and _ensure_utc(order_pre.reservation_expires_at) <= now
        ):
            db.rollback()
            expire_stale_order_reservations(db, order_ids=[order_pre.id])
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Order reservation window has elapsed; please create a new order.",
            )

        if order_pre.order_status != OrderStatus.PENDING_PAYMENT:
            order_status_val = order_pre.order_status.value
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Order cannot initiate payment while status is '{order_status_val}'.",
            )

        if order_pre.payment_status not in {
            OrderPaymentStatus.UNPAID,
            OrderPaymentStatus.PAYMENT_PENDING,
            OrderPaymentStatus.FAILED,
        }:
            pay_status_val = order_pre.payment_status.value
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Order payment state '{pay_status_val}' cannot initiate a new payment.",
            )

        locked_attempts = list(
            db.scalars(
                select(PaymentAttempt)
                .where(PaymentAttempt.order_id == order_pre.id)
                .order_by(PaymentAttempt.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            ).all()
        )
        for existing_att in locked_attempts:
            if existing_att.status == PaymentAttemptStatus.AUTHORIZED:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="An authorized payment attempt exists and cannot be superseded without verified provider cancellation/void.",
                )
            if existing_att.status in {
                PaymentAttemptStatus.INITIATED,
                PaymentAttemptStatus.PENDING_CUSTOMER_ACTION,
            }:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="An active in-flight payment attempt already exists for this order.",
                )

        attempt = PaymentAttempt(
            id=uuid.uuid4(),
            order_id=order_pre.id,
            buyer_user_id=buyer_user.id,
            provider=provider.provider_name,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            currency=order_pre.currency,
            amount=order_pre.total_amount,
            status=PaymentAttemptStatus.INITIATED,
            initiated_at=now,
            expires_at=order_pre.reservation_expires_at,
        )
        db.add(attempt)
        if order_pre.payment_status in {
            OrderPaymentStatus.UNPAID,
            OrderPaymentStatus.FAILED,
        }:
            order_pre.payment_status = OrderPaymentStatus.PAYMENT_PENDING

        record_audit_event(
            db,
            actor_user_id=buyer_user.id,
            action="payment_attempt_initiated",
            entity_type="order",
            entity_id=order_pre.id,
            details={
                "order_number": order_pre.order_number,
                "payment_attempt_id": str(attempt.id),
                "provider": provider.provider_name,
                "amount": str(attempt.amount),
                "currency": attempt.currency,
            },
            ip_address=ip_address,
        )
        attempt_id = attempt.id
        order_number = order_pre.order_number
        amount = attempt.amount
        currency = attempt.currency
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Concurrent payment initiation conflict for this order.",
            ) from exc

    # Phase B (External Provider Call — ZERO DB LOCKS / ZERO OPEN TX):
    try:
        intent_res = provider.create_payment_intent(
            PaymentIntentRequest(
                attempt_id=attempt_id,
                order_id=order_id,
                order_number=order_number,
                amount=amount,
                currency=currency,
                idempotency_key=idempotency_key,
            )
        )
    except PaymentProviderDisabledError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=exc.message
        ) from exc
    except PaymentProviderError as exc:
        now_fail = datetime.now(UTC)
        if exc.retryable:
            # M2: Transient timeout/unavailability must never mark attempt FAILED or claim no upstream intent.
            # Keep status=INITIATED under uq_payment_attempt_single_in_flight so same-key retry or reconcile recovers safely.
            locked_order_err = db.scalar(
                select(Order)
                .where(Order.id == order_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if locked_order_err is not None:
                record_audit_event(
                    db,
                    actor_user_id=buyer_user.id,
                    action="payment_attempt_provider_retryable_error",
                    entity_type="order",
                    entity_id=order_id,
                    details={
                        "payment_attempt_id": str(attempt_id),
                        "error_code": exc.code,
                        "retryable": True,
                    },
                    ip_address=ip_address,
                )
                db.commit()
            else:
                db.rollback()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Payment provider could not confirm initialization; retry with the same Idempotency-Key or reconcile payment status.",
            ) from exc

        # Confirmed non-retryable rejection: acquire canonical Order -> PaymentAttempt locks before failing.
        locked_order_fail = db.scalar(
            select(Order)
            .where(Order.id == order_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        locked_attempts_fail = list(
            db.scalars(
                select(PaymentAttempt)
                .where(PaymentAttempt.order_id == order_id)
                .order_by(PaymentAttempt.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            ).all()
        )
        failed_attempt = next(
            (a for a in locked_attempts_fail if a.id == attempt_id), None
        )
        if (
            failed_attempt is not None
            and failed_attempt.status == PaymentAttemptStatus.INITIATED
        ):
            failed_attempt.status = PaymentAttemptStatus.FAILED
            failed_attempt.failure_code = exc.code
            failed_attempt.failure_reason = exc.message
            failed_attempt.failed_at = now_fail
            has_protected = _has_other_protected_attempt(
                locked_attempts_fail, exclude_attempt_id=failed_attempt.id
            )
            if (
                locked_order_fail is not None
                and not has_protected
                and locked_order_fail.order_status == OrderStatus.PENDING_PAYMENT
                and locked_order_fail.payment_status
                in {OrderPaymentStatus.UNPAID, OrderPaymentStatus.PAYMENT_PENDING}
            ):
                locked_order_fail.payment_status = OrderPaymentStatus.FAILED
            record_audit_event(
                db,
                actor_user_id=buyer_user.id,
                action="payment_attempt_provider_error",
                entity_type="order",
                entity_id=order_id,
                details={
                    "payment_attempt_id": str(attempt_id),
                    "error_code": exc.code,
                    "retryable": False,
                },
                ip_address=ip_address,
            )
            db.commit()
        else:
            db.rollback()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Payment provider rejected payment intent initialization.",
        ) from exc

    # Phase C (Short DB Tx #2): Persist provider intent cleanly on PaymentAttempt.
    locked_attempt = db.scalar(
        select(PaymentAttempt)
        .where(PaymentAttempt.id == attempt_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_attempt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment attempt record disappeared during initiation.",
        )

    if locked_attempt.provider_order_id is None:
        locked_attempt.provider_order_id = intent_res.provider_order_id
    if not locked_attempt.client_action_payload:
        locked_attempt.client_action_payload = intent_res.client_action_payload
    if locked_attempt.status == PaymentAttemptStatus.INITIATED:
        locked_attempt.status = PaymentAttemptStatus.PENDING_CUSTOMER_ACTION

    db.commit()
    return locked_attempt, True


def _apply_verified_capture_under_canonical_locks(
    db: Session,
    *,
    locked_diamonds: dict[uuid.UUID, Diamond],
    locked_order: Order,
    locked_subs: list[SupplierOrder],
    locked_reservations: list[InventoryReservation],
    locked_attempts: list[PaymentAttempt],
    locked_refunds: list[PaymentRefund],
    target_attempt: PaymentAttempt,
    provider_order_id: str | None,
    provider_payment_id: str | None,
    captured_amount: Decimal | None,
    captured_currency: str | None,
    actor_user_id: uuid.UUID | None,
    ip_address: str | None,
) -> uuid.UUID | None:
    """Apply verified capture under canonical locks; returns pending refund ID if late refund intent was created."""
    captured_amount = _validate_monetary_decimal_or_422(
        captured_amount, field_name="captured_amount"
    )
    if target_attempt.status in {
        PaymentAttemptStatus.CAPTURED,
        PaymentAttemptStatus.CAPTURE_ANOMALY,
    }:
        return None

    now = datetime.now(UTC)
    if provider_order_id and target_attempt.provider_order_id is None:
        target_attempt.provider_order_id = provider_order_id
    if provider_payment_id and target_attempt.provider_payment_id is None:
        target_attempt.provider_payment_id = provider_payment_id

    # Duplicate capture from a secondary attempt on an already-paid/refund-pending order:
    other_captured = any(
        att.id != target_attempt.id
        and att.status
        in {PaymentAttemptStatus.CAPTURED, PaymentAttemptStatus.CAPTURE_ANOMALY}
        for att in locked_attempts
    )
    if other_captured or locked_order.payment_status in {
        OrderPaymentStatus.CAPTURED,
        OrderPaymentStatus.CAPTURED_LATE_PENDING_REFUND,
        OrderPaymentStatus.CAPTURE_MISMATCH,
        OrderPaymentStatus.REFUND_PENDING,
        OrderPaymentStatus.PARTIALLY_REFUNDED,
        OrderPaymentStatus.REFUNDED,
    }:
        actual_amount = captured_amount if captured_amount and captured_amount > 0 else target_attempt.amount
        actual_currency = (captured_currency or target_attempt.currency).upper()
        target_attempt.status = PaymentAttemptStatus.CAPTURE_ANOMALY
        target_attempt.captured_amount = actual_amount
        target_attempt.captured_currency = actual_currency
        target_attempt.captured_at = now
        target_attempt.anomaly_reason = "Duplicate capture on an order already paid or in refund state."

        existing_dup_refund = next(
            (
                r
                for r in locked_refunds
                if r.payment_attempt_id == target_attempt.id
                and r.reason == "duplicate_capture_on_paid_order"
            ),
            None,
        )
        if existing_dup_refund is None:
            refund = PaymentRefund(
                id=uuid.uuid4(),
                order_id=locked_order.id,
                payment_attempt_id=target_attempt.id,
                provider=target_attempt.provider,
                idempotency_key=f"refund:{target_attempt.id}:duplicate_capture",
                currency=actual_currency,
                amount=actual_amount,
                reason="duplicate_capture_on_paid_order",
                status=PaymentRefundStatus.REQUIRES_MANUAL_INTERVENTION,
                initiated_by_user_id=actor_user_id,
            )
            db.add(refund)
        finance_service.post_anomaly_cash_receipt_under_locks(
            db,
            order=locked_order,
            payment_attempt_id=target_attempt.id,
            captured_amount=actual_amount,
            currency=actual_currency,
            reason="duplicate_capture_on_paid_order",
            actor_user_id=actor_user_id,
        )
        record_audit_event(
            db,
            actor_user_id=actor_user_id,
            action="payment_duplicate_capture_anomaly",
            entity_type="order",
            entity_id=locked_order.id,
            details={
                "payment_attempt_id": str(target_attempt.id),
                "captured_amount": str(actual_amount),
                "captured_currency": actual_currency,
            },
            ip_address=ip_address,
        )
        return None

    # Branch 1: Amount or Currency Mismatch -> NEVER confirm order or consume stock.
    is_mismatch = (
        captured_amount is None
        or captured_amount <= Decimal("0.00")
        or captured_amount != locked_order.total_amount
        or not captured_currency
        or captured_currency.upper() != locked_order.currency.upper()
    )
    if is_mismatch:
        actual_amount = (
            captured_amount
            if captured_amount is not None and captured_amount > Decimal("0.00")
            else target_attempt.amount
        )
        actual_currency = (captured_currency or target_attempt.currency).upper()

        released_cnt = 0
        for res in locked_reservations:
            if res.status == ReservationStatus.ACTIVE:
                diamond = locked_diamonds.get(res.diamond_id)
                if diamond is not None:
                    if diamond.quantity_reserved < res.quantity:
                        raise RuntimeError(
                            f"Invariant breach on mismatch release for diamond {diamond.id}."
                        )
                    diamond.quantity_reserved -= res.quantity
                res.status = ReservationStatus.RELEASED
                res.released_at = now
                released_cnt += 1

        for sub in locked_subs:
            if sub.fulfilment_status in {
                SupplierFulfilmentStatus.PENDING_PAYMENT,
                SupplierFulfilmentStatus.AWAITING_CONFIRMATION,
            }:
                sub.fulfilment_status = SupplierFulfilmentStatus.CANCELLED
                sub.cancelled_at = now
                sub.cancellation_reason = "Capture amount or currency mismatch."

        mismatch_detail = (
            f"Expected {locked_order.total_amount} {locked_order.currency}, "
            f"captured {captured_amount} {captured_currency}."
        )
        target_attempt.status = PaymentAttemptStatus.CAPTURE_ANOMALY
        target_attempt.captured_amount = actual_amount
        target_attempt.captured_currency = actual_currency
        target_attempt.captured_at = now
        target_attempt.anomaly_reason = mismatch_detail

        locked_order.order_status = OrderStatus.REQUIRES_REFUND
        locked_order.payment_status = OrderPaymentStatus.CAPTURE_MISMATCH
        locked_order.cancellation_reason = mismatch_detail

        existing_mismatch_refund = next(
            (
                r
                for r in locked_refunds
                if r.payment_attempt_id == target_attempt.id
                and r.reason == "capture_amount_or_currency_mismatch"
            ),
            None,
        )
        if existing_mismatch_refund is None:
            refund = PaymentRefund(
                id=uuid.uuid4(),
                order_id=locked_order.id,
                payment_attempt_id=target_attempt.id,
                provider=target_attempt.provider,
                idempotency_key=f"refund:{target_attempt.id}:capture_mismatch",
                currency=actual_currency,
                amount=actual_amount,
                reason="capture_amount_or_currency_mismatch",
                status=PaymentRefundStatus.REQUIRES_MANUAL_INTERVENTION,
                initiated_by_user_id=actor_user_id,
            )
            db.add(refund)

        finance_service.post_anomaly_cash_receipt_under_locks(
            db,
            order=locked_order,
            payment_attempt_id=target_attempt.id,
            captured_amount=actual_amount,
            currency=actual_currency,
            reason="capture_amount_or_currency_mismatch",
            actor_user_id=actor_user_id,
        )
        record_audit_event(
            db,
            actor_user_id=actor_user_id,
            action="payment_capture_mismatch_anomaly",
            entity_type="order",
            entity_id=locked_order.id,
            details={
                "payment_attempt_id": str(target_attempt.id),
                "expected_amount": str(locked_order.total_amount),
                "expected_currency": locked_order.currency,
                "captured_amount": str(actual_amount),
                "captured_currency": actual_currency,
                "released_reservations": released_cnt,
            },
            ip_address=ip_address,
        )
        return None

    # Branch 2: Late Capture (order already cancelled/expired, TTL elapsed, or reservations inactive)
    all_res_active = bool(locked_reservations) and all(
        r.status == ReservationStatus.ACTIVE for r in locked_reservations
    )
    order_expired = _ensure_utc(locked_order.reservation_expires_at) <= now
    is_late = (
        locked_order.order_status != OrderStatus.PENDING_PAYMENT
        or order_expired
        or not all_res_active
    )
    if is_late:
        released_cnt = 0
        for res in locked_reservations:
            if res.status == ReservationStatus.ACTIVE:
                diamond = locked_diamonds.get(res.diamond_id)
                if diamond is not None:
                    if diamond.quantity_reserved < res.quantity:
                        raise RuntimeError(
                            f"Invariant breach on late-capture release for diamond {diamond.id}."
                        )
                    diamond.quantity_reserved -= res.quantity
                res.status = ReservationStatus.EXPIRED
                res.released_at = now
                released_cnt += 1

        for sub in locked_subs:
            if sub.fulfilment_status == SupplierFulfilmentStatus.PENDING_PAYMENT:
                sub.fulfilment_status = SupplierFulfilmentStatus.CANCELLED
                sub.cancelled_at = now
                sub.cancellation_reason = (
                    "Late payment captured after reservation expiry or cancellation."
                )

        target_attempt.status = PaymentAttemptStatus.CAPTURED
        target_attempt.captured_amount = captured_amount
        target_attempt.captured_currency = captured_currency.upper()
        target_attempt.captured_at = now

        locked_order.order_status = OrderStatus.REQUIRES_REFUND
        locked_order.payment_status = OrderPaymentStatus.CAPTURED_LATE_PENDING_REFUND
        if not locked_order.cancellation_reason:
            locked_order.cancellation_reason = (
                "Late payment captured after reservation expiry or cancellation."
            )

        existing_late_refund = next(
            (
                r
                for r in locked_refunds
                if r.payment_attempt_id == target_attempt.id
                and r.reason == "late_capture_after_expiry"
            ),
            None,
        )
        if existing_late_refund is None:
            refund = PaymentRefund(
                id=uuid.uuid4(),
                order_id=locked_order.id,
                payment_attempt_id=target_attempt.id,
                provider=target_attempt.provider,
                idempotency_key=f"refund:{target_attempt.id}:late_capture",
                currency=captured_currency.upper(),
                amount=captured_amount,
                reason="late_capture_after_expiry",
                status=PaymentRefundStatus.PENDING,
                initiated_by_user_id=actor_user_id,
            )
            db.add(refund)
            pending_refund_id: uuid.UUID | None = refund.id
        else:
            pending_refund_id = (
                existing_late_refund.id
                if existing_late_refund.status
                in {PaymentRefundStatus.PENDING, PaymentRefundStatus.FAILED}
                else None
            )

        finance_service.post_anomaly_cash_receipt_under_locks(
            db,
            order=locked_order,
            payment_attempt_id=target_attempt.id,
            captured_amount=captured_amount,
            currency=captured_currency.upper(),
            reason="late_capture_after_expiry",
            actor_user_id=actor_user_id,
        )
        record_audit_event(
            db,
            actor_user_id=actor_user_id,
            action="payment_captured_late_refund_required",
            entity_type="order",
            entity_id=locked_order.id,
            details={
                "payment_attempt_id": str(target_attempt.id),
                "captured_amount": str(captured_amount),
                "captured_currency": captured_currency.upper(),
                "refund_id": str(pending_refund_id) if pending_refund_id else None,
                "released_reservations": released_cnt,
            },
            ip_address=ip_address,
        )
        return pending_refund_id

    # Branch 2B: Capture arrived after attempt was explicitly cancelled/voided/expired/failed while order is still pending.
    if target_attempt.status in {
        PaymentAttemptStatus.CANCELLED,
        PaymentAttemptStatus.EXPIRED,
        PaymentAttemptStatus.FAILED,
        PaymentAttemptStatus.SUPERSEDED,
    }:
        released_cnt = 0
        for res in locked_reservations:
            if res.status == ReservationStatus.ACTIVE:
                diamond = locked_diamonds.get(res.diamond_id)
                if diamond is not None:
                    if diamond.quantity_reserved < res.quantity:
                        raise RuntimeError(
                            f"Invariant breach on post-void capture release for diamond {diamond.id}."
                        )
                    diamond.quantity_reserved -= res.quantity
                res.status = ReservationStatus.RELEASED
                res.released_at = now
                released_cnt += 1

        for sub in locked_subs:
            if sub.fulfilment_status == SupplierFulfilmentStatus.PENDING_PAYMENT:
                sub.fulfilment_status = SupplierFulfilmentStatus.CANCELLED
                sub.cancelled_at = now
                sub.cancellation_reason = (
                    "Late capture received on cancelled/voided payment attempt."
                )

        target_attempt.status = PaymentAttemptStatus.CAPTURE_ANOMALY
        target_attempt.captured_amount = captured_amount
        target_attempt.captured_currency = captured_currency.upper()
        target_attempt.captured_at = now
        target_attempt.anomaly_reason = (
            "Capture received after payment attempt cancellation/void or expiry."
        )

        locked_order.order_status = OrderStatus.REQUIRES_REFUND
        locked_order.payment_status = OrderPaymentStatus.CAPTURE_MISMATCH
        if not locked_order.cancellation_reason:
            locked_order.cancellation_reason = (
                "Late capture received on cancelled/voided payment attempt."
            )

        existing_void_cap_refund = next(
            (
                r
                for r in locked_refunds
                if r.payment_attempt_id == target_attempt.id
                and r.reason == "capture_after_attempt_cancelled_or_voided"
            ),
            None,
        )
        if existing_void_cap_refund is None:
            refund = PaymentRefund(
                id=uuid.uuid4(),
                order_id=locked_order.id,
                payment_attempt_id=target_attempt.id,
                provider=target_attempt.provider,
                idempotency_key=f"refund:{target_attempt.id}:capture_after_void",
                currency=captured_currency.upper(),
                amount=captured_amount,
                reason="capture_after_attempt_cancelled_or_voided",
                status=PaymentRefundStatus.REQUIRES_MANUAL_INTERVENTION,
                initiated_by_user_id=actor_user_id,
            )
            db.add(refund)

        finance_service.post_anomaly_cash_receipt_under_locks(
            db,
            order=locked_order,
            payment_attempt_id=target_attempt.id,
            captured_amount=captured_amount,
            currency=captured_currency.upper(),
            reason="capture_after_attempt_cancelled_or_voided",
            actor_user_id=actor_user_id,
        )
        record_audit_event(
            db,
            actor_user_id=actor_user_id,
            action="payment_capture_after_void_anomaly",
            entity_type="order",
            entity_id=locked_order.id,
            details={
                "payment_attempt_id": str(target_attempt.id),
                "captured_amount": str(captured_amount),
                "captured_currency": captured_currency.upper(),
                "released_reservations": released_cnt,
            },
            ip_address=ip_address,
        )
        return None

    # Branch 3: Happy Path In-Time Matching Capture -> consume reservations & decrement stock once.
    consumed_cnt = 0
    for res in locked_reservations:
        diamond = locked_diamonds.get(res.diamond_id)
        if diamond is None:
            raise RuntimeError(
                f"Missing diamond {res.diamond_id} during reservation consumption."
            )
        if diamond.quantity_reserved < res.quantity or diamond.quantity_available < res.quantity:
            raise RuntimeError(
                f"Inventory invariant breach consuming reservation for diamond {diamond.id}."
            )
        diamond.quantity_reserved -= res.quantity
        diamond.quantity_available -= res.quantity
        if (diamond.quantity_available - diamond.quantity_reserved) <= 0:
            # Preserve listing_status=PUBLISHED on sell-out per Stage 5.2.1 business rule #8.
            diamond.is_available = False
        res.status = ReservationStatus.CONSUMED
        res.released_at = now
        consumed_cnt += 1

    for att in locked_attempts:
        if att.id == target_attempt.id:
            att.status = PaymentAttemptStatus.CAPTURED
            att.captured_amount = captured_amount
            att.captured_currency = captured_currency.upper()
            att.captured_at = now
        elif att.status in {
            PaymentAttemptStatus.INITIATED,
            PaymentAttemptStatus.PENDING_CUSTOMER_ACTION,
            PaymentAttemptStatus.AUTHORIZED,
        }:
            att.status = PaymentAttemptStatus.SUPERSEDED

    for sub in locked_subs:
        if sub.fulfilment_status == SupplierFulfilmentStatus.PENDING_PAYMENT:
            sub.fulfilment_status = SupplierFulfilmentStatus.AWAITING_CONFIRMATION

    locked_order.order_status = OrderStatus.CONFIRMED
    locked_order.payment_status = OrderPaymentStatus.CAPTURED

    finance_service.post_capture_ledger_entries_under_locks(
        db,
        locked_order=locked_order,
        locked_subs=locked_subs,
        payment_attempt_id=target_attempt.id,
        captured_amount=captured_amount,
        actor_user_id=actor_user_id,
    )

    record_audit_event(
        db,
        actor_user_id=actor_user_id,
        action="payment_captured_order_confirmed",
        entity_type="order",
        entity_id=locked_order.id,
        details={
            "payment_attempt_id": str(target_attempt.id),
            "captured_amount": str(captured_amount),
            "captured_currency": captured_currency.upper(),
            "consumed_reservations": consumed_cnt,
        },
        ip_address=ip_address,
    )
    return None


def _apply_verified_failure_under_canonical_locks(
    db: Session,
    *,
    locked_order: Order,
    locked_attempts: list[PaymentAttempt],
    target_attempt: PaymentAttempt,
    provider_order_id: str | None,
    provider_payment_id: str | None,
    failure_code: str | None,
    failure_reason: str | None,
    actor_user_id: uuid.UUID | None,
    ip_address: str | None,
) -> None:
    if target_attempt.status in {
        PaymentAttemptStatus.CAPTURED,
        PaymentAttemptStatus.CAPTURE_ANOMALY,
        PaymentAttemptStatus.AUTHORIZED,
        PaymentAttemptStatus.FAILED,
        PaymentAttemptStatus.EXPIRED,
        PaymentAttemptStatus.CANCELLED,
    }:
        return

    now = datetime.now(UTC)
    if provider_order_id and target_attempt.provider_order_id is None:
        target_attempt.provider_order_id = provider_order_id
    if provider_payment_id and target_attempt.provider_payment_id is None:
        target_attempt.provider_payment_id = provider_payment_id

    target_attempt.status = PaymentAttemptStatus.FAILED
    target_attempt.failure_code = failure_code or "payment_failed"
    target_attempt.failure_reason = failure_reason or "Payment failed at provider."
    target_attempt.failed_at = now

    has_captured_or_authorized = _has_other_protected_attempt(
        locked_attempts, exclude_attempt_id=target_attempt.id
    )
    if (
        not has_captured_or_authorized
        and locked_order.order_status == OrderStatus.PENDING_PAYMENT
        and locked_order.payment_status
        in {OrderPaymentStatus.UNPAID, OrderPaymentStatus.PAYMENT_PENDING}
    ):
        locked_order.payment_status = OrderPaymentStatus.FAILED

    record_audit_event(
        db,
        actor_user_id=actor_user_id,
        action="payment_attempt_failed",
        entity_type="order",
        entity_id=locked_order.id,
        details={
            "payment_attempt_id": str(target_attempt.id),
            "failure_code": target_attempt.failure_code,
        },
        ip_address=ip_address,
    )


def _apply_verified_cancelled_under_canonical_locks(
    db: Session,
    *,
    locked_order: Order,
    locked_attempts: list[PaymentAttempt],
    target_attempt: PaymentAttempt,
    provider_order_id: str | None,
    provider_payment_id: str | None,
    failure_code: str | None,
    failure_reason: str | None,
    actor_user_id: uuid.UUID | None,
    ip_address: str | None,
) -> None:
    """Apply verified provider void/cancellation under canonical locks without downgrading terminal captures."""
    if target_attempt.status not in {
        PaymentAttemptStatus.INITIATED,
        PaymentAttemptStatus.PENDING_CUSTOMER_ACTION,
        PaymentAttemptStatus.AUTHORIZED,
    }:
        return

    now = datetime.now(UTC)
    if provider_order_id and target_attempt.provider_order_id is None:
        target_attempt.provider_order_id = provider_order_id
    if provider_payment_id and target_attempt.provider_payment_id is None:
        target_attempt.provider_payment_id = provider_payment_id

    prior_status = target_attempt.status
    target_attempt.status = PaymentAttemptStatus.CANCELLED
    target_attempt.failure_code = failure_code or "payment_cancelled"
    target_attempt.failure_reason = (
        failure_reason or "Payment authorization cancelled or voided at provider."
    )
    target_attempt.failed_at = now

    has_protected = _has_other_protected_attempt(
        locked_attempts, exclude_attempt_id=target_attempt.id
    )
    if (
        not has_protected
        and locked_order.order_status == OrderStatus.PENDING_PAYMENT
        and locked_order.payment_status
        in {
            OrderPaymentStatus.UNPAID,
            OrderPaymentStatus.PAYMENT_PENDING,
            OrderPaymentStatus.AUTHORIZED,
        }
    ):
        locked_order.payment_status = OrderPaymentStatus.FAILED

    record_audit_event(
        db,
        actor_user_id=actor_user_id,
        action="payment_attempt_cancelled_by_provider",
        entity_type="order",
        entity_id=locked_order.id,
        details={
            "payment_attempt_id": str(target_attempt.id),
            "prior_status": prior_status.value,
            "failure_code": target_attempt.failure_code,
        },
        ip_address=ip_address,
    )


def _apply_verified_authorized_under_canonical_locks(
    db: Session,
    *,
    locked_order: Order,
    locked_attempts: list[PaymentAttempt],
    target_attempt: PaymentAttempt,
    provider_order_id: str | None,
    provider_payment_id: str | None,
    actor_user_id: uuid.UUID | None,
    ip_address: str | None,
) -> None:
    if target_attempt.status not in {
        PaymentAttemptStatus.INITIATED,
        PaymentAttemptStatus.PENDING_CUSTOMER_ACTION,
    }:
        return

    now = datetime.now(UTC)
    if provider_order_id and target_attempt.provider_order_id is None:
        target_attempt.provider_order_id = provider_order_id
    if provider_payment_id and target_attempt.provider_payment_id is None:
        target_attempt.provider_payment_id = provider_payment_id

    target_attempt.status = PaymentAttemptStatus.AUTHORIZED
    target_attempt.authorized_at = now

    if locked_order.order_status == OrderStatus.PENDING_PAYMENT and locked_order.payment_status in {
        OrderPaymentStatus.UNPAID,
        OrderPaymentStatus.PAYMENT_PENDING,
        OrderPaymentStatus.FAILED,
    }:
        locked_order.payment_status = OrderPaymentStatus.AUTHORIZED

    record_audit_event(
        db,
        actor_user_id=actor_user_id,
        action="payment_attempt_authorized",
        entity_type="order",
        entity_id=locked_order.id,
        details={"payment_attempt_id": str(target_attempt.id)},
        ip_address=ip_address,
    )


def dispatch_pending_refund(
    db: Session,
    *,
    refund_id: uuid.UUID,
    provider: PaymentProvider,
    settings: Settings,
    actor_user_id: uuid.UUID | None = None,
    confirm_anomaly_refund: bool = False,
    ip_address: str | None = None,
) -> PaymentRefund:
    """Two-phase lease-protected refund dispatch with no DB locks held during external calls."""
    _ensure_payments_enabled(provider=provider, settings=settings)

    unlocked_order_id = db.scalar(
        select(PaymentRefund.order_id).where(PaymentRefund.id == refund_id)
    )
    if unlocked_order_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Payment refund not found."
        )

    # Phase 1 (Short Tx #1): Acquire canonical locks Order -> PaymentAttempt -> PaymentRefund & claim lease.
    now = datetime.now(UTC)
    locked_order = db.scalar(
        select(Order)
        .where(Order.id == unlocked_order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    locked_attempts = {
        a.id: a
        for a in db.scalars(
            select(PaymentAttempt)
            .where(PaymentAttempt.order_id == unlocked_order_id)
            .order_by(PaymentAttempt.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    }
    locked_refund = db.scalar(
        select(PaymentRefund)
        .where(PaymentRefund.id == refund_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_order is None or locked_refund is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Payment refund not found."
        )

    if locked_refund.status == PaymentRefundStatus.SUCCEEDED:
        # Release row locks immediately on idempotent no-op return (L1).
        db.commit()
        return locked_refund

    if (
        locked_refund.status == PaymentRefundStatus.REQUIRES_MANUAL_INTERVENTION
        and not confirm_anomaly_refund
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Capture anomaly refund requires explicit admin confirmation before dispatch.",
        )

    if locked_refund.status == PaymentRefundStatus.PROCESSING:
        if (
            locked_refund.last_dispatched_at is not None
            and (now - _ensure_utc(locked_refund.last_dispatched_at)).total_seconds()
            < REFUND_DISPATCH_LEASE_SECONDS
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Refund dispatch lease is currently active in another worker.",
            )

    attempt = locked_attempts.get(locked_refund.payment_attempt_id)
    if attempt is None or not attempt.provider_payment_id:
        locked_refund.status = PaymentRefundStatus.FAILED
        locked_refund.failure_reason = "missing_provider_payment_id"
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot dispatch provider refund without provider_payment_id.",
        )

    prior_status = locked_refund.status
    prior_attempt_count = locked_refund.attempt_count
    locked_refund.status = PaymentRefundStatus.PROCESSING
    locked_refund.attempt_count = prior_attempt_count + 1
    locked_refund.last_dispatched_at = now
    if actor_user_id is not None:
        locked_refund.initiated_by_user_id = actor_user_id

    claimed_generation = locked_refund.attempt_count
    req_dto = RefundCreateRequest(
        refund_id=locked_refund.id,
        payment_attempt_id=locked_refund.payment_attempt_id,
        provider_payment_id=attempt.provider_payment_id,
        amount=locked_refund.amount,
        currency=locked_refund.currency,
        idempotency_key=locked_refund.idempotency_key,
        reason=locked_refund.reason,
    )
    existing_provider_refund_id = locked_refund.provider_refund_id
    record_audit_event(
        db,
        actor_user_id=actor_user_id,
        action="payment_refund_dispatch_claimed",
        entity_type="order",
        entity_id=locked_order.id,
        details={
            "refund_id": str(locked_refund.id),
            "prior_status": prior_status.value,
            "confirm_anomaly_refund": confirm_anomaly_refund,
            "anomaly_confirmed": (
                prior_status == PaymentRefundStatus.REQUIRES_MANUAL_INTERVENTION
                and confirm_anomaly_refund
            ),
            "attempt_count": claimed_generation,
            "amount": str(locked_refund.amount),
            "currency": locked_refund.currency,
        },
        ip_address=ip_address,
    )
    db.commit()

    # Phase 2 (NO DB LOCKS / NO OPEN TX): Reconcile prior uncertain attempts first, then create_refund if needed.
    provider_result: ProviderRefundResult | None = None
    dispatch_error_msg: str | None = None
    try:
        if prior_attempt_count > 0 or existing_provider_refund_id:
            status_res = provider.fetch_refund_status(
                refund_id=req_dto.refund_id,
                idempotency_key=req_dto.idempotency_key,
                provider_refund_id=existing_provider_refund_id,
            )
            if status_res.status in {"succeeded", "pending", "processing"}:
                provider_result = status_res

        if provider_result is None:
            provider_result = provider.create_refund(req_dto)
    except PaymentProviderError as exc:
        dispatch_error_msg = f"{exc.code}: {exc.message}"
    except Exception as exc:
        logger.error(
            "Unexpected refund provider failure refund_id=%s error=%s",
            req_dto.refund_id,
            exc.__class__.__name__,
        )
        dispatch_error_msg = f"unexpected_provider_error:{exc.__class__.__name__}"

    # Phase 3 (Short Tx #2): Persist provider outcome under canonical lock Order -> PaymentRefund.
    done_now = datetime.now(UTC)
    locked_order_2 = db.scalar(
        select(Order)
        .where(Order.id == unlocked_order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    locked_refund_2 = db.scalar(
        select(PaymentRefund)
        .where(PaymentRefund.id == refund_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_order_2 is None or locked_refund_2 is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Payment refund not found."
        )

    # Guard against stale lease overwrite if another worker already succeeded or superseded generation
    if locked_refund_2.status == PaymentRefundStatus.SUCCEEDED:
        db.commit()
        return locked_refund_2
    if locked_refund_2.attempt_count != claimed_generation:
        db.commit()
        return locked_refund_2

    if provider_result is not None and provider_result.status == "succeeded":
        locked_refund_2.status = PaymentRefundStatus.SUCCEEDED
        locked_refund_2.provider_refund_id = provider_result.provider_refund_id
        locked_refund_2.failure_reason = None
        locked_refund_2.processed_at = done_now
        if locked_order_2.order_status == OrderStatus.REQUIRES_REFUND:
            locked_order_2.order_status = OrderStatus.CANCELLED
        locked_order_2.payment_status = OrderPaymentStatus.REFUNDED
        locked_order_2.cancelled_at = locked_order_2.cancelled_at or done_now
        finance_service.post_refund_reversal_under_locks(
            db,
            locked_order=locked_order_2,
            locked_refund=locked_refund_2,
            actor_user_id=actor_user_id,
        )
        record_audit_event(
            db,
            actor_user_id=actor_user_id,
            action="payment_refund_succeeded",
            entity_type="order",
            entity_id=locked_order_2.id,
            details={
                "refund_id": str(locked_refund_2.id),
                "provider_refund_id": locked_refund_2.provider_refund_id,
                "amount": str(locked_refund_2.amount),
                "currency": locked_refund_2.currency,
            },
            ip_address=ip_address,
        )
    elif provider_result is not None and provider_result.status in {
        "pending",
        "processing",
    }:
        locked_refund_2.status = PaymentRefundStatus.PROCESSING
        if provider_result.provider_refund_id:
            locked_refund_2.provider_refund_id = provider_result.provider_refund_id
        locked_order_2.payment_status = OrderPaymentStatus.REFUND_PENDING
    else:
        locked_refund_2.status = PaymentRefundStatus.FAILED
        locked_refund_2.failure_reason = (
            dispatch_error_msg
            or (
                f"{provider_result.failure_code}: {provider_result.failure_reason}"
                if provider_result
                else "refund_failed"
            )
        )[:500]
        record_audit_event(
            db,
            actor_user_id=actor_user_id,
            action="payment_refund_dispatch_failed",
            entity_type="order",
            entity_id=locked_order_2.id,
            details={
                "refund_id": str(locked_refund_2.id),
                "attempt_count": claimed_generation,
            },
            ip_address=ip_address,
        )

    db.commit()
    return locked_refund_2


def process_payment_webhook(
    db: Session,
    *,
    raw_body: bytes,
    headers: dict[str, str],
    provider: PaymentProvider,
    settings: Settings,
    ip_address: str | None = None,
) -> tuple[PaymentWebhookEvent, str]:
    """Verify raw-body signature before DB writes and apply event + business state in one atomic tx."""
    _ensure_payments_enabled(provider=provider, settings=settings)

    # 1. Verify raw-body signature BEFORE any database read/write.
    try:
        verified = provider.verify_and_parse_webhook(raw_body=raw_body, headers=headers)
    except PaymentProviderDisabledError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=exc.message
        ) from exc
    except WebhookSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=exc.message
        ) from exc
    except PaymentProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=exc.message
        ) from exc

    # M3: Defensively validate finite/precision decimal bounds BEFORE any DB write.
    _validate_monetary_decimal_or_422(verified.captured_amount, field_name="amount")

    payload_sha256 = hashlib.sha256(raw_body).hexdigest()
    allowlisted_payload = _allowlisted_webhook_payload(verified)
    now = datetime.now(UTC)

    pending_refund_to_dispatch: uuid.UUID | None = None

    try:
        # 2. Insert unique webhook event inside savepoint (same transaction as business changes).
        webhook_event = PaymentWebhookEvent(
            id=uuid.uuid4(),
            provider=verified.provider,
            provider_event_id=verified.provider_event_id,
            event_type=verified.event_type,
            signature_verified=True,
            payload_sha256=payload_sha256,
            sanitized_payload=allowlisted_payload,
            processing_status=PaymentWebhookProcessingStatus.RECEIVED,
            received_at=now,
        )
        try:
            with db.begin_nested():
                db.add(webhook_event)
                db.flush()
        except IntegrityError as dup_exc:
            # Concurrent duplicate blocks until first tx commits/rolls back; re-query locked row.
            existing_event = db.scalar(
                select(PaymentWebhookEvent)
                .where(
                    PaymentWebhookEvent.provider == verified.provider,
                    PaymentWebhookEvent.provider_event_id == verified.provider_event_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if existing_event is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Webhook deduplication conflict.",
                ) from dup_exc
            if existing_event.payload_sha256 != payload_sha256:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Duplicate webhook event ID received with mismatched payload digest.",
                ) from dup_exc
            if existing_event.processing_status in {
                PaymentWebhookProcessingStatus.PROCESSED,
                PaymentWebhookProcessingStatus.IGNORED,
                PaymentWebhookProcessingStatus.UNMATCHED,
                PaymentWebhookProcessingStatus.FAILED,
            }:
                db.commit()
                return existing_event, "duplicate"
            webhook_event = existing_event

        # 3. Handle unsupported event types cleanly without modifying inventory/orders.
        if verified.event_type not in _SUPPORTED_WEBHOOK_EVENT_TYPES:
            webhook_event.processing_status = PaymentWebhookProcessingStatus.IGNORED
            webhook_event.processed_at = datetime.now(UTC)
            db.commit()
            return webhook_event, "ignored"

        # 4. Resolve target attempt or refund (unlocked) before acquiring canonical locks.
        attempt_ref: PaymentAttempt | None = None
        if verified.attempt_id is not None:
            attempt_ref = db.get(PaymentAttempt, verified.attempt_id)
        if attempt_ref is None and verified.provider_order_id:
            attempt_ref = db.scalar(
                select(PaymentAttempt).where(
                    PaymentAttempt.provider == verified.provider,
                    PaymentAttempt.provider_order_id == verified.provider_order_id,
                )
            )
        if attempt_ref is None and verified.provider_payment_id:
            attempt_ref = db.scalar(
                select(PaymentAttempt).where(
                    PaymentAttempt.provider == verified.provider,
                    PaymentAttempt.provider_payment_id == verified.provider_payment_id,
                )
            )

        target_order_id: uuid.UUID | None = (
            attempt_ref.order_id if attempt_ref is not None else None
        )
        refund_ref: PaymentRefund | None = None
        if target_order_id is None and verified.event_type in {
            "refund.processed",
            "refund.failed",
        }:
            if verified.provider_refund_id:
                refund_ref = db.scalar(
                    select(PaymentRefund).where(
                        PaymentRefund.provider == verified.provider,
                        PaymentRefund.provider_refund_id == verified.provider_refund_id,
                    )
                )
            if refund_ref is not None:
                target_order_id = refund_ref.order_id

        if target_order_id is None:
            webhook_event.processing_status = PaymentWebhookProcessingStatus.UNMATCHED
            webhook_event.processing_error = "unmatched_payment_target"
            webhook_event.processed_at = datetime.now(UTC)
            record_audit_event(
                db,
                actor_user_id=None,
                action="payment_webhook_unmatched",
                entity_type="payment_webhook_event",
                entity_id=webhook_event.id,
                details={
                    "provider": verified.provider,
                    "provider_event_id": verified.provider_event_id,
                    "event_type": verified.event_type,
                },
                ip_address=ip_address,
            )
            db.commit()
            return webhook_event, "unmatched"

        # 5. Acquire canonical global locks (Diamond -> Order -> SupplierOrder -> Reservation -> Attempt -> Refund).
        (
            locked_diamonds,
            locked_order,
            locked_subs,
            locked_reservations,
            locked_attempts,
            locked_refunds,
        ) = _acquire_canonical_order_locks(db, order_id=target_order_id)

        locked_attempt = (
            next((a for a in locked_attempts if a.id == attempt_ref.id), None)
            if attempt_ref is not None
            else None
        )

        if (
            verified.event_type in _PAYMENT_LIFECYCLE_EVENT_TYPES
            and locked_attempt is None
        ):
            webhook_event.payment_attempt_id = None
            webhook_event.order_id = None
            webhook_event.processing_status = PaymentWebhookProcessingStatus.UNMATCHED
            webhook_event.processing_error = "unmatched_payment_attempt"
            webhook_event.processed_at = datetime.now(UTC)
            record_audit_event(
                db,
                actor_user_id=None,
                action="payment_webhook_unmatched",
                entity_type="payment_webhook_event",
                entity_id=webhook_event.id,
                details={
                    "provider": verified.provider,
                    "provider_event_id": verified.provider_event_id,
                    "event_type": verified.event_type,
                    "reason": "unmatched_payment_attempt",
                },
                ip_address=ip_address,
            )
            db.commit()
            return webhook_event, "unmatched"

        if locked_attempt is not None:
            identifier_conflict = _find_attempt_identifier_conflict(
                db,
                provider_name=verified.provider,
                locked_attempt=locked_attempt,
                supplied_attempt_id=verified.attempt_id,
                supplied_provider_order_id=verified.provider_order_id,
                supplied_provider_payment_id=verified.provider_payment_id,
            )
            if identifier_conflict is not None:
                webhook_event.payment_attempt_id = None
                webhook_event.order_id = None
                webhook_event.processing_status = PaymentWebhookProcessingStatus.FAILED
                webhook_event.processing_error = (
                    f"provider_identifier_mismatch:{identifier_conflict}"[:255]
                )
                webhook_event.processed_at = datetime.now(UTC)
                record_audit_event(
                    db,
                    actor_user_id=None,
                    action="payment_webhook_identifier_mismatch",
                    entity_type="payment_webhook_event",
                    entity_id=webhook_event.id,
                    details={
                        "provider": verified.provider,
                        "provider_event_id": verified.provider_event_id,
                        "event_type": verified.event_type,
                        "conflict_reason": identifier_conflict,
                        "resolved_attempt_id": str(locked_attempt.id),
                        "resolved_order_id": str(locked_order.id),
                        "supplied_attempt_id": (
                            str(verified.attempt_id) if verified.attempt_id else None
                        ),
                        "supplied_provider_order_id": verified.provider_order_id,
                        "supplied_provider_payment_id": verified.provider_payment_id,
                    },
                    ip_address=ip_address,
                )
                db.commit()
                return webhook_event, "failed"

        if verified.event_type == "payment.captured":
            pending_refund_to_dispatch = _apply_verified_capture_under_canonical_locks(
                db,
                locked_diamonds=locked_diamonds,
                locked_order=locked_order,
                locked_subs=locked_subs,
                locked_reservations=locked_reservations,
                locked_attempts=locked_attempts,
                locked_refunds=locked_refunds,
                target_attempt=locked_attempt,
                provider_order_id=verified.provider_order_id,
                provider_payment_id=verified.provider_payment_id,
                captured_amount=verified.captured_amount,
                captured_currency=verified.captured_currency,
                actor_user_id=None,
                ip_address=ip_address,
            )
        elif verified.event_type == "payment.authorized":
            _apply_verified_authorized_under_canonical_locks(
                db,
                locked_order=locked_order,
                locked_attempts=locked_attempts,
                target_attempt=locked_attempt,
                provider_order_id=verified.provider_order_id,
                provider_payment_id=verified.provider_payment_id,
                actor_user_id=None,
                ip_address=ip_address,
            )
        elif verified.event_type == "payment.failed":
            _apply_verified_failure_under_canonical_locks(
                db,
                locked_order=locked_order,
                locked_attempts=locked_attempts,
                target_attempt=locked_attempt,
                provider_order_id=verified.provider_order_id,
                provider_payment_id=verified.provider_payment_id,
                failure_code=verified.failure_code,
                failure_reason=verified.failure_reason,
                actor_user_id=None,
                ip_address=ip_address,
            )
        elif verified.event_type in {"payment.cancelled", "payment.voided"}:
            _apply_verified_cancelled_under_canonical_locks(
                db,
                locked_order=locked_order,
                locked_attempts=locked_attempts,
                target_attempt=locked_attempt,
                provider_order_id=verified.provider_order_id,
                provider_payment_id=verified.provider_payment_id,
                failure_code=verified.failure_code,
                failure_reason=verified.failure_reason,
                actor_user_id=None,
                ip_address=ip_address,
            )
        elif verified.event_type in {"refund.processed", "refund.failed"}:
            locked_refund = next(
                (
                    r
                    for r in locked_refunds
                    if (
                        refund_ref is not None and r.id == refund_ref.id
                    )
                    or (
                        verified.provider_refund_id
                        and r.provider_refund_id == verified.provider_refund_id
                    )
                    or (
                        locked_attempt is not None
                        and r.payment_attempt_id == locked_attempt.id
                    )
                ),
                None,
            )
            if locked_refund is None:
                webhook_event.payment_attempt_id = None
                webhook_event.order_id = None
                webhook_event.processing_status = PaymentWebhookProcessingStatus.UNMATCHED
                webhook_event.processing_error = "unmatched_refund_record"
                webhook_event.processed_at = datetime.now(UTC)
                record_audit_event(
                    db,
                    actor_user_id=None,
                    action="payment_webhook_unmatched",
                    entity_type="payment_webhook_event",
                    entity_id=webhook_event.id,
                    details={
                        "provider": verified.provider,
                        "provider_event_id": verified.provider_event_id,
                        "event_type": verified.event_type,
                        "reason": "unmatched_refund_record",
                    },
                    ip_address=ip_address,
                )
                db.commit()
                return webhook_event, "unmatched"
            if verified.event_type == "refund.processed":
                locked_refund.status = PaymentRefundStatus.SUCCEEDED
                if verified.provider_refund_id:
                    locked_refund.provider_refund_id = verified.provider_refund_id
                locked_refund.failure_reason = None
                locked_refund.processed_at = datetime.now(UTC)
                if locked_order.order_status == OrderStatus.REQUIRES_REFUND:
                    locked_order.order_status = OrderStatus.CANCELLED
                locked_order.payment_status = OrderPaymentStatus.REFUNDED
                locked_order.cancelled_at = locked_order.cancelled_at or datetime.now(UTC)
                finance_service.post_refund_reversal_under_locks(
                    db,
                    locked_order=locked_order,
                    locked_refund=locked_refund,
                    actor_user_id=None,
                )
            elif locked_refund.status != PaymentRefundStatus.SUCCEEDED:
                locked_refund.status = PaymentRefundStatus.FAILED
                locked_refund.failure_reason = verified.failure_reason or "refund_failed_webhook"

        webhook_event.payment_attempt_id = locked_attempt.id if locked_attempt else None
        webhook_event.order_id = locked_order.id
        webhook_event.processing_status = PaymentWebhookProcessingStatus.PROCESSED
        webhook_event.processed_at = datetime.now(UTC)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    # 6. Post-commit notifications & refund dispatch (outside DB locks).
    if locked_order.payment_status == OrderPaymentStatus.CAPTURED and verified.event_type == "payment.captured":
        notification_service.emit_notification_and_email(
            db,
            user_id=locked_order.buyer_user_id,
            event_type="payment_received",
            title=f"Payment Confirmed for {locked_order.order_number}",
            message=f"Payment of {locked_order.total_amount} {locked_order.currency} has been captured.",
            idempotency_key=f"pay_recv:{locked_order.id}:{verified.provider_event_id}",
            settings=settings,
            entity_type="order",
            entity_id=locked_order.id,
            action_url=f"/orders/{locked_order.id}",
        )
        db.commit()
    elif verified.event_type in {"payment.failed", "payment.cancelled", "payment.voided"}:
        notification_service.emit_notification_and_email(
            db,
            user_id=locked_order.buyer_user_id,
            event_type="payment_failed",
            title=f"Payment Update for {locked_order.order_number}",
            message=f"Payment attempt status changed via {verified.event_type}.",
            idempotency_key=f"pay_fail:{locked_order.id}:{verified.provider_event_id}",
            settings=settings,
            entity_type="order",
            entity_id=locked_order.id,
            action_url=f"/orders/{locked_order.id}",
        )
        db.commit()
    elif verified.event_type == "refund.processed":
        notification_service.emit_notification_and_email(
            db,
            user_id=locked_order.buyer_user_id,
            event_type="refund_completed",
            title=f"Refund Completed for {locked_order.order_number}",
            message=f"Your refund for order {locked_order.order_number} has been processed.",
            idempotency_key=f"ref_done:{locked_order.id}:{verified.provider_event_id}",
            settings=settings,
            entity_type="order",
            entity_id=locked_order.id,
            action_url=f"/orders/{locked_order.id}",
        )
        db.commit()

    if pending_refund_to_dispatch is not None:
        try:
            dispatch_pending_refund(
                db,
                refund_id=pending_refund_to_dispatch,
                provider=provider,
                settings=settings,
                actor_user_id=None,
                ip_address=ip_address,
            )
        except Exception as exc:
            logger.warning(
                "Post-commit late-capture refund dispatch deferred refund_id=%s error=%s",
                pending_refund_to_dispatch,
                exc.__class__.__name__,
            )

    return webhook_event, "processed"


def reconcile_order_payment(
    db: Session,
    *,
    order_id: uuid.UUID,
    actor_user: User,
    provider: PaymentProvider,
    settings: Settings,
    attempt_id: uuid.UUID | None = None,
    ip_address: str | None = None,
) -> tuple[Order, PaymentAttempt]:
    """Authenticated payment reconciliation polling provider strictly outside DB locks."""
    _ensure_payments_enabled(provider=provider, settings=settings)

    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Order not found."
        )

    if actor_user.role == PlatformRole.CUSTOMER:
        _verify_order_buyer_access(db, order=order, user=actor_user)
    elif actor_user.role != PlatformRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions to reconcile order payment.",
        )

    if attempt_id is not None:
        target_attempt = db.scalar(
            select(PaymentAttempt).where(
                PaymentAttempt.id == attempt_id,
                PaymentAttempt.order_id == order.id,
            )
        )
    else:
        attempts = list(
            db.scalars(
                select(PaymentAttempt)
                .where(PaymentAttempt.order_id == order.id)
                .order_by(PaymentAttempt.created_at.desc())
            ).all()
        )
        target_attempt = next(
            (
                a
                for a in attempts
                if a.status
                in {
                    PaymentAttemptStatus.AUTHORIZED,
                    PaymentAttemptStatus.PENDING_CUSTOMER_ACTION,
                    PaymentAttemptStatus.INITIATED,
                }
            ),
            attempts[0] if attempts else None,
        )

    if target_attempt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No payment attempt exists for this order.",
        )

    target_attempt_id = target_attempt.id
    target_provider_order_id = target_attempt.provider_order_id
    target_provider_payment_id = target_attempt.provider_payment_id
    target_idempotency_key = target_attempt.idempotency_key
    target_order_number = order.order_number
    target_amount = target_attempt.amount
    target_currency = target_attempt.currency
    attempt_was_initiated = target_attempt.status == PaymentAttemptStatus.INITIATED

    # Release read transaction BEFORE calling provider.
    db.rollback()

    # Phase 2 (ZERO DB LOCKS / ZERO OPEN TX): Fetch provider status (or recover intent if INITIATED).
    try:
        provider_status: ProviderPaymentStatusResult = provider.fetch_payment_status(
            attempt_id=target_attempt_id,
            provider_order_id=target_provider_order_id,
            provider_payment_id=target_provider_payment_id,
        )
        recovered_intent = None
        if provider_status.status == "not_found" and attempt_was_initiated:
            # Recover Phase B/C crash cleanly without double-charging if provider never received intent.
            recovered_intent = provider.create_payment_intent(
                PaymentIntentRequest(
                    attempt_id=target_attempt_id,
                    order_id=order_id,
                    order_number=target_order_number,
                    amount=target_amount,
                    currency=target_currency,
                    idempotency_key=target_idempotency_key,
                )
            )
    except PaymentProviderDisabledError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=exc.message
        ) from exc
    except PaymentProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to fetch payment status from provider.",
        ) from exc

    # Phase 3 (Canonical Locked Tx): Apply reconciled state atomically.
    pending_refund_to_dispatch: uuid.UUID | None = None
    (
        locked_diamonds,
        locked_order,
        locked_subs,
        locked_reservations,
        locked_attempts,
        locked_refunds,
    ) = _acquire_canonical_order_locks(db, order_id=order_id)

    locked_attempt = next(
        (a for a in locked_attempts if a.id == target_attempt_id), None
    )
    if locked_attempt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment attempt not found under lock.",
        )

    if recovered_intent is not None:
        reconcile_conflict = _find_attempt_identifier_conflict(
            db,
            provider_name=recovered_intent.provider,
            locked_attempt=locked_attempt,
            supplied_attempt_id=None,
            supplied_provider_order_id=recovered_intent.provider_order_id,
            supplied_provider_payment_id=None,
        )
    elif provider_status.status != "not_found":
        reconcile_conflict = _find_attempt_identifier_conflict(
            db,
            provider_name=provider_status.provider,
            locked_attempt=locked_attempt,
            supplied_attempt_id=provider_status.attempt_id,
            supplied_provider_order_id=provider_status.provider_order_id,
            supplied_provider_payment_id=provider_status.provider_payment_id,
        )
    else:
        reconcile_conflict = None

    if reconcile_conflict is not None:
        record_audit_event(
            db,
            actor_user_id=actor_user.id,
            action="payment_reconciliation_identifier_mismatch",
            entity_type="order",
            entity_id=locked_order.id,
            details={
                "payment_attempt_id": str(locked_attempt.id),
                "conflict_reason": reconcile_conflict,
                "provider_status": provider_status.status,
                "supplied_attempt_id": (
                    str(provider_status.attempt_id)
                    if provider_status.attempt_id
                    else None
                ),
                "supplied_provider_order_id": (
                    recovered_intent.provider_order_id
                    if recovered_intent is not None
                    else provider_status.provider_order_id
                ),
                "supplied_provider_payment_id": provider_status.provider_payment_id,
            },
            ip_address=ip_address,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Provider returned conflicting payment identifiers during reconciliation.",
        )

    if recovered_intent is not None and locked_attempt.status == PaymentAttemptStatus.INITIATED:
        locked_attempt.provider_order_id = recovered_intent.provider_order_id
        locked_attempt.client_action_payload = recovered_intent.client_action_payload
        locked_attempt.status = PaymentAttemptStatus.PENDING_CUSTOMER_ACTION
    elif provider_status.status == "captured":
        pending_refund_to_dispatch = _apply_verified_capture_under_canonical_locks(
            db,
            locked_diamonds=locked_diamonds,
            locked_order=locked_order,
            locked_subs=locked_subs,
            locked_reservations=locked_reservations,
            locked_attempts=locked_attempts,
            locked_refunds=locked_refunds,
            target_attempt=locked_attempt,
            provider_order_id=provider_status.provider_order_id,
            provider_payment_id=provider_status.provider_payment_id,
            captured_amount=provider_status.captured_amount,
            captured_currency=provider_status.captured_currency,
            actor_user_id=actor_user.id,
            ip_address=ip_address,
        )
    elif provider_status.status == "authorized":
        _apply_verified_authorized_under_canonical_locks(
            db,
            locked_order=locked_order,
            locked_attempts=locked_attempts,
            target_attempt=locked_attempt,
            provider_order_id=provider_status.provider_order_id,
            provider_payment_id=provider_status.provider_payment_id,
            actor_user_id=actor_user.id,
            ip_address=ip_address,
        )
    elif provider_status.status == "failed":
        _apply_verified_failure_under_canonical_locks(
            db,
            locked_order=locked_order,
            locked_attempts=locked_attempts,
            target_attempt=locked_attempt,
            provider_order_id=provider_status.provider_order_id,
            provider_payment_id=provider_status.provider_payment_id,
            failure_code=provider_status.failure_code,
            failure_reason=provider_status.failure_reason,
            actor_user_id=actor_user.id,
            ip_address=ip_address,
        )
    elif provider_status.status == "cancelled":
        _apply_verified_cancelled_under_canonical_locks(
            db,
            locked_order=locked_order,
            locked_attempts=locked_attempts,
            target_attempt=locked_attempt,
            provider_order_id=provider_status.provider_order_id,
            provider_payment_id=provider_status.provider_payment_id,
            failure_code=provider_status.failure_code,
            failure_reason=provider_status.failure_reason,
            actor_user_id=actor_user.id,
            ip_address=ip_address,
        )
    elif provider_status.status == "pending" and locked_attempt.status == PaymentAttemptStatus.INITIATED:
        if provider_status.provider_order_id and locked_attempt.provider_order_id is None:
            locked_attempt.provider_order_id = provider_status.provider_order_id
        locked_attempt.status = PaymentAttemptStatus.PENDING_CUSTOMER_ACTION

    db.commit()

    if pending_refund_to_dispatch is not None:
        try:
            dispatch_pending_refund(
                db,
                refund_id=pending_refund_to_dispatch,
                provider=provider,
                settings=settings,
                actor_user_id=actor_user.id,
                ip_address=ip_address,
            )
        except Exception as exc:
            logger.warning(
                "Post-reconcile refund dispatch deferred refund_id=%s error=%s",
                pending_refund_to_dispatch,
                exc.__class__.__name__,
            )

    return locked_order, locked_attempt


def to_buyer_payment_attempt_out(attempt: PaymentAttempt) -> BuyerPaymentAttemptOut:
    """Serialize sanitized buyer-facing payment attempt without internal keys/fingerprints."""
    expose_client_action = attempt.status in {
        PaymentAttemptStatus.INITIATED,
        PaymentAttemptStatus.PENDING_CUSTOMER_ACTION,
    }
    return BuyerPaymentAttemptOut(
        id=attempt.id,
        order_id=attempt.order_id,
        provider=attempt.provider,
        currency=attempt.currency,
        amount=attempt.amount,
        captured_amount=attempt.captured_amount,
        captured_currency=attempt.captured_currency,
        status=attempt.status,
        provider_order_id=attempt.provider_order_id,
        client_action_payload=(
            attempt.client_action_payload if expose_client_action else None
        ),
        failure_code=attempt.failure_code,
        failure_reason=attempt.failure_reason,
        initiated_at=attempt.initiated_at,
        expires_at=attempt.expires_at,
        authorized_at=attempt.authorized_at,
        captured_at=attempt.captured_at,
        failed_at=attempt.failed_at,
        created_at=attempt.created_at,
        updated_at=attempt.updated_at,
    )


def to_buyer_payment_refund_out(refund: PaymentRefund) -> BuyerPaymentRefundOut:
    """Serialize sanitized buyer-facing refund status without internal dispatch metadata."""
    return BuyerPaymentRefundOut(
        id=refund.id,
        order_id=refund.order_id,
        payment_attempt_id=refund.payment_attempt_id,
        currency=refund.currency,
        amount=refund.amount,
        reason=refund.reason,
        status=refund.status,
        failure_reason=refund.failure_reason,
        processed_at=refund.processed_at,
        created_at=refund.created_at,
        updated_at=refund.updated_at,
    )


def to_admin_payment_refund_out(
    refund: PaymentRefund, *, order_number: str | None = None
) -> AdminPaymentRefundOut:
    """Serialize admin payment refund view omitting idempotency keys."""
    return AdminPaymentRefundOut(
        id=refund.id,
        order_id=refund.order_id,
        order_number=order_number,
        payment_attempt_id=refund.payment_attempt_id,
        provider=refund.provider,
        currency=refund.currency,
        amount=refund.amount,
        reason=refund.reason,
        status=refund.status,
        provider_refund_id=refund.provider_refund_id,
        attempt_count=refund.attempt_count,
        last_dispatched_at=refund.last_dispatched_at,
        failure_reason=refund.failure_reason,
        initiated_by_user_id=refund.initiated_by_user_id,
        processed_at=refund.processed_at,
        created_at=refund.created_at,
        updated_at=refund.updated_at,
    )


def get_buyer_order_payment_status(
    db: Session,
    *,
    order_id: uuid.UUID,
    buyer_user: User,
) -> BuyerOrderPaymentStatusOut:
    """Return buyer-scoped order payment status, attempts, and refunds with safe expiry check."""
    _require_customer_role(buyer_user)
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Order not found."
        )
    _verify_order_buyer_access(db, order=order, user=buyer_user)

    attempts = list(
        db.scalars(
            select(PaymentAttempt)
            .where(PaymentAttempt.order_id == order.id)
            .order_by(PaymentAttempt.created_at.desc(), PaymentAttempt.id.asc())
        ).all()
    )
    refunds = list(
        db.scalars(
            select(PaymentRefund)
            .where(PaymentRefund.order_id == order.id)
            .order_by(PaymentRefund.created_at.desc(), PaymentRefund.id.asc())
        ).all()
    )

    # Guard lazy expiry strictly: NEVER attempt expiry if order is non-pending or any attempt is protected.
    protected_statuses = {
        PaymentAttemptStatus.AUTHORIZED,
        PaymentAttemptStatus.CAPTURED,
        PaymentAttemptStatus.CAPTURE_ANOMALY,
    }
    can_safely_reconcile_expiry = (
        order.order_status == OrderStatus.PENDING_PAYMENT
        and order.payment_status
        in {
            OrderPaymentStatus.UNPAID,
            OrderPaymentStatus.PAYMENT_PENDING,
            OrderPaymentStatus.FAILED,
        }
        and _ensure_utc(order.reservation_expires_at) <= datetime.now(UTC)
        and not any(a.status in protected_statuses for a in attempts)
    )
    if can_safely_reconcile_expiry:
        if expire_stale_order_reservations(db, order_ids=[order.id]) > 0:
            db.expire_all()
            order = db.get(Order, order_id)
            assert order is not None
            attempts = list(
                db.scalars(
                    select(PaymentAttempt)
                    .where(PaymentAttempt.order_id == order.id)
                    .order_by(PaymentAttempt.created_at.desc(), PaymentAttempt.id.asc())
                ).all()
            )
            refunds = list(
                db.scalars(
                    select(PaymentRefund)
                    .where(PaymentRefund.order_id == order.id)
                    .order_by(PaymentRefund.created_at.desc(), PaymentRefund.id.asc())
                ).all()
            )

    return BuyerOrderPaymentStatusOut(
        order_id=order.id,
        order_number=order.order_number,
        order_status=order.order_status,
        payment_status=order.payment_status,
        currency=order.currency,
        total_amount=order.total_amount,
        reservation_expires_at=order.reservation_expires_at,
        attempts=[to_buyer_payment_attempt_out(a) for a in attempts],
        refunds=[to_buyer_payment_refund_out(r) for r in refunds],
    )


def get_admin_order_payments(
    db: Session,
    *,
    order_id: uuid.UUID,
) -> AdminOrderPaymentDetailOut:
    """Return full admin payment diagnostics for an order without raw payloads or secrets."""
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Order not found."
        )

    attempts = list(
        db.scalars(
            select(PaymentAttempt)
            .where(PaymentAttempt.order_id == order.id)
            .order_by(PaymentAttempt.created_at.desc(), PaymentAttempt.id.asc())
        ).all()
    )
    refunds = list(
        db.scalars(
            select(PaymentRefund)
            .where(PaymentRefund.order_id == order.id)
            .order_by(PaymentRefund.created_at.desc(), PaymentRefund.id.asc())
        ).all()
    )
    webhook_events = list(
        db.scalars(
            select(PaymentWebhookEvent)
            .where(PaymentWebhookEvent.order_id == order.id)
            .order_by(PaymentWebhookEvent.received_at.desc(), PaymentWebhookEvent.id.asc())
        ).all()
    )

    return AdminOrderPaymentDetailOut(
        order_id=order.id,
        order_number=order.order_number,
        order_status=order.order_status,
        payment_status=order.payment_status,
        currency=order.currency,
        total_amount=order.total_amount,
        reservation_expires_at=order.reservation_expires_at,
        attempts=[
            AdminPaymentAttemptOut(
                id=a.id,
                order_id=a.order_id,
                buyer_user_id=a.buyer_user_id,
                provider=a.provider,
                currency=a.currency,
                amount=a.amount,
                captured_amount=a.captured_amount,
                captured_currency=a.captured_currency,
                status=a.status,
                provider_order_id=a.provider_order_id,
                provider_payment_id=a.provider_payment_id,
                failure_code=a.failure_code,
                failure_reason=a.failure_reason,
                anomaly_reason=a.anomaly_reason,
                initiated_at=a.initiated_at,
                expires_at=a.expires_at,
                authorized_at=a.authorized_at,
                captured_at=a.captured_at,
                failed_at=a.failed_at,
                created_at=a.created_at,
                updated_at=a.updated_at,
            )
            for a in attempts
        ],
        refunds=[
            to_admin_payment_refund_out(r, order_number=order.order_number)
            for r in refunds
        ],
        webhook_events=[
            AdminPaymentWebhookEventOut(
                id=ev.id,
                provider=ev.provider,
                provider_event_id=ev.provider_event_id,
                event_type=ev.event_type,
                payment_attempt_id=ev.payment_attempt_id,
                order_id=ev.order_id,
                signature_verified=ev.signature_verified,
                payload_sha256=ev.payload_sha256,
                sanitized_payload=ev.sanitized_payload,
                processing_status=ev.processing_status,
                processing_error=ev.processing_error,
                received_at=ev.received_at,
                processed_at=ev.processed_at,
                created_at=ev.created_at,
            )
            for ev in webhook_events
        ],
    )


def list_admin_payment_refunds(
    db: Session,
    *,
    status_filter: PaymentRefundStatus | None = None,
    order_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> AdminPaymentRefundListResponse:
    """List paginated durable payment refunds for admin exception oversight."""
    filters = []
    if status_filter is not None:
        filters.append(PaymentRefund.status == status_filter)
    if order_id is not None:
        filters.append(PaymentRefund.order_id == order_id)

    total = int(
        db.scalar(select(func.count(PaymentRefund.id)).where(*filters)) or 0
    )
    total_pages = max(1, math.ceil(total / page_size))

    rows = db.execute(
        select(PaymentRefund, Order.order_number)
        .join(Order, Order.id == PaymentRefund.order_id)
        .where(*filters)
        .order_by(PaymentRefund.created_at.desc(), PaymentRefund.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return AdminPaymentRefundListResponse(
        items=[
            to_admin_payment_refund_out(refund, order_number=order_number)
            for refund, order_number in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )
