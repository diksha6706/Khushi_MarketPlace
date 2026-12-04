"""Stage 5.2.1 Order creation, request fingerprinting, inventory reservation, cancellation, and expiry."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
import math
from typing import Literal
import uuid

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.models.business import (
    BusinessAccount,
    BusinessMembership,
    BusinessType,
    MembershipStatus,
    OnboardingStatus,
)
from app.models.diamond import Diamond
from app.models.enquiry import (
    DiamondEnquiry,
    DiamondQuotation,
    EnquiryStatus,
    QuotationStatus,
)
from app.models.order import (
    InventoryReservation,
    Order,
    OrderItem,
    OrderItemSourceType,
    OrderPaymentStatus,
    OrderStatus,
    ReservationStatus,
    SupplierFulfilmentStatus,
    SupplierOrder,
)
from app.models.payment import PaymentAttempt, PaymentAttemptStatus
from app.models.supplier import SupplierProfile
from app.models.user import User
from app.schemas.order import (
    BuyerSupplierOrderOut,
    OrderCreateRequest,
    OrderItemOut,
    OrderListResponse,
    OrderOut,
    OrderSummaryOut,
)
from app.core.config import Settings, get_settings
from app.services import finance_service, notification_service
from app.services.audit_service import record_audit_event
from app.services.enquiry_service import (
    _assert_diamond_eligible_for_trade,
    _ensure_utc,
    _require_customer_role,
    _validate_b2b_buyer_access,
)

MAX_MONETARY_AMOUNT = Decimal("999999999999.99")
ReleaseOutcome = Literal["released", "already_expired", "not_cancellable"]


def _acquire_idempotency_advisory_lock(
    db: Session,
    *,
    buyer_user_id: uuid.UUID,
    idempotency_key: str,
) -> None:
    """Acquire deterministic transaction-scoped PostgreSQL advisory lock for (buyer_user_id, idempotency_key).

    Key derivation: SHA-256 of "order_idemp:<buyer_user_id>:<idempotency_key>" split into two signed 32-bit
    integers (int4, int4) for pg_advisory_xact_lock. Any 64-bit hash collision simply serializes on the lock while
    the database unique constraint uq_order_buyer_idempotency_key authoritatively preserves uniqueness.
    Always acquired as Lock #0 (before Diamond/Order/Enquiry locks) to prevent lock-order inversion.
    """
    digest = hashlib.sha256(
        f"order_idemp:{buyer_user_id}:{idempotency_key}".encode("utf-8")
    ).digest()
    key_high = int.from_bytes(digest[0:4], "big", signed=True)
    key_low = int.from_bytes(digest[4:8], "big", signed=True)
    db.execute(
        text("SELECT pg_advisory_xact_lock(:key_high, :key_low)"),
        {"key_high": key_high, "key_low": key_low},
    )


def _generate_order_number() -> str:
    return f"KH-ORD-{uuid.uuid4().hex[:10].upper()}"


def _generate_sub_order_number(order_number: str, index: int) -> str:
    return f"{order_number}-{index:02d}"


def _validate_idempotency_key(raw_key: str) -> str:
    cleaned = raw_key.strip()
    if len(cleaned) < 8 or len(cleaned) > 128 or any(ord(c) < 32 for c in cleaned):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Idempotency-Key must be 8 to 128 printable characters.",
        )
    return cleaned


def _compute_request_fingerprint(
    *,
    buyer_user_id: uuid.UUID,
    payload: OrderCreateRequest,
) -> str:
    """Compute canonical SHA-256 fingerprint for idempotency comparison.

    Strict payload semantics: catalogue items normalize omitted quantity to 1 via OrderCreateItemIn; quotation
    items preserve explicit vs omitted quantity verbatim so a mismatched quantity cannot silently match None.
    """
    canonical_items = sorted(
        [
            {
                "source_type": item.source_type.value,
                "diamond_id": str(item.diamond_id),
                "quotation_id": str(item.quotation_id) if item.quotation_id else None,
                "quantity": item.quantity,
            }
            for item in payload.items
        ],
        key=lambda row: (row["diamond_id"], row["source_type"], row["quotation_id"] or ""),
    )
    canonical = {
        "buyer_user_id": str(buyer_user_id),
        "buyer_business_id": (
            str(payload.buyer_business_id) if payload.buyer_business_id else None
        ),
        "items": canonical_items,
        "shipping_address": payload.shipping_address.model_dump(mode="json"),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _verify_order_buyer_access(
    db: Session,
    *,
    order: Order,
    user: User,
) -> BusinessAccount | None:
    _require_customer_role(user)
    if order.buyer_business_id is not None:
        return _validate_b2b_buyer_access(
            db, user=user, business_id=order.buyer_business_id
        )
    if order.buyer_user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this order.",
        )
    return None


def _to_order_out(
    db: Session,
    *,
    order: Order,
) -> OrderOut:
    buyer_user = order.buyer_user or db.get(User, order.buyer_user_id)
    buyer_business = (
        order.buyer_business
        if order.buyer_business_id is not None and order.buyer_business is not None
        else (
            db.get(BusinessAccount, order.buyer_business_id)
            if order.buyer_business_id is not None
            else None
        )
    )
    if buyer_business is not None:
        buyer_kind = "b2b_buyer"
        buyer_display_name = buyer_business.trade_name or buyer_business.legal_name
    else:
        buyer_kind = "collector"
        buyer_display_name = buyer_user.full_name if buyer_user else "Collector"

    sup_ids = {so.supplier_profile_id for so in order.supplier_orders}
    sup_map: dict[uuid.UUID, SupplierProfile] = {}
    if sup_ids:
        for sp in db.scalars(
            select(SupplierProfile).where(SupplierProfile.id.in_(sup_ids))
        ).all():
            sup_map[sp.id] = sp

    res_by_item_id: dict[uuid.UUID, InventoryReservation] = {
        r.order_item_id: r for r in order.reservations
    }

    supplier_orders_out: list[BuyerSupplierOrderOut] = []
    for sub in sorted(order.supplier_orders, key=lambda s: s.sub_order_number):
        sp = sup_map.get(sub.supplier_profile_id)
        sub_items = [
            it for it in order.items if it.supplier_order_id == sub.id
        ]
        items_out: list[OrderItemOut] = []
        for it in sub_items:
            res = res_by_item_id.get(it.id)
            items_out.append(
                OrderItemOut(
                    id=it.id,
                    supplier_order_id=it.supplier_order_id,
                    diamond_id=it.diamond_id,
                    source_type=it.source_type,
                    enquiry_id=it.enquiry_id,
                    quotation_id=it.quotation_id,
                    sku_snapshot=it.sku_snapshot,
                    title_snapshot=it.title_snapshot,
                    origin_type_snapshot=it.origin_type_snapshot,
                    shape_snapshot=it.shape_snapshot,
                    carat_snapshot=it.carat_snapshot,
                    color_snapshot=it.color_snapshot,
                    clarity_snapshot=it.clarity_snapshot,
                    currency=it.currency,
                    unit_price_per_carat=it.unit_price_per_carat,
                    unit_total_price=it.unit_total_price,
                    quantity=it.quantity,
                    line_total=it.line_total,
                    reservation_status=res.status if res else None,
                    reservation_expires_at=res.expires_at if res else None,
                )
            )

        supplier_orders_out.append(
            BuyerSupplierOrderOut(
                id=sub.id,
                sub_order_number=sub.sub_order_number,
                supplier_profile_id=sub.supplier_profile_id,
                supplier_display_name=sp.display_name if sp else "Verified Supplier",
                supplier_origin_hub=sp.origin_hub if sp else None,
                fulfilment_status=sub.fulfilment_status,
                currency=sub.currency,
                gross_amount=sub.gross_amount,
                tracking_number=sub.tracking_number,
                carrier_name=sub.carrier_name,
                fulfilment_notes=sub.fulfilment_notes,
                confirmed_at=sub.confirmed_at,
                packed_at=sub.packed_at,
                shipped_at=sub.shipped_at,
                delivered_at=sub.delivered_at,
                completed_at=sub.completed_at,
                cancelled_at=sub.cancelled_at,
                cancellation_reason=sub.cancellation_reason,
                items=items_out,
            )
        )

    return OrderOut(
        id=order.id,
        order_number=order.order_number,
        buyer_business_id=order.buyer_business_id,
        buyer_kind=buyer_kind,
        buyer_display_name=buyer_display_name,
        currency=order.currency,
        subtotal_amount=order.subtotal_amount,
        tax_amount=order.tax_amount,
        total_amount=order.total_amount,
        order_status=order.order_status,
        payment_status=order.payment_status,
        shipping_snapshot=order.shipping_snapshot,
        reservation_expires_at=order.reservation_expires_at,
        cancelled_at=order.cancelled_at,
        cancellation_reason=order.cancellation_reason,
        created_at=order.created_at,
        updated_at=order.updated_at,
        supplier_orders=supplier_orders_out,
    )


def _load_order_bundle(db: Session, *, order_id: uuid.UUID) -> Order:
    order = db.scalar(
        select(Order)
        .options(
            selectinload(Order.supplier_orders),
            selectinload(Order.items),
            selectinload(Order.reservations),
            selectinload(Order.buyer_user),
            selectinload(Order.buyer_business),
        )
        .where(Order.id == order_id)
    )
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        )
    return order


def _release_reservations_for_order_under_canonical_locks(
    db: Session,
    *,
    order_id: uuid.UUID,
    target_order_status: OrderStatus,
    target_payment_status: OrderPaymentStatus | None,
    target_reservation_status: ReservationStatus,
    cancellation_reason: str,
    actor_user_id: uuid.UUID | None,
    audit_action: str,
    ip_address: str | None = None,
    require_expired_before: datetime | None = None,
    reject_if_expired: bool = False,
) -> ReleaseOutcome:
    """Release all active reservations of a pending_payment order in strict Diamond-first lock order."""
    # Step 1: Collect distinct diamond IDs unlocked so Diamond locks always precede Order locks.
    diamond_ids = sorted(
        {
            did
            for did in db.scalars(
                select(OrderItem.diamond_id).where(OrderItem.order_id == order_id)
            ).all()
        }
    )

    now = datetime.now(UTC)

    # Step 2: Canonical lock #1 — Diamond rows sorted by ID ASC (populate_existing=True refreshes any cached identity-map state).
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

    # Step 3: Canonical lock #2 — Order (populate_existing=True guarantees fresh post-lock state when caller preloaded Order).
    locked_order = db.scalar(
        select(Order)
        .where(Order.id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    cancellable_payment_statuses = {
        OrderPaymentStatus.UNPAID,
        OrderPaymentStatus.PAYMENT_PENDING,
        OrderPaymentStatus.FAILED,
    }
    if (
        locked_order is None
        or locked_order.order_status != OrderStatus.PENDING_PAYMENT
        or locked_order.payment_status not in cancellable_payment_statuses
    ):
        return "not_cancellable"

    expires_at_utc = _ensure_utc(locked_order.reservation_expires_at)
    if require_expired_before is not None and expires_at_utc > require_expired_before:
        return "not_cancellable"

    if reject_if_expired and expires_at_utc <= now:
        effective_order_status = OrderStatus.CANCELLED
        effective_payment_status: OrderPaymentStatus | None = OrderPaymentStatus.EXPIRED
        effective_reservation_status = ReservationStatus.EXPIRED
        effective_reason = "Order reservation window elapsed before payment capture."
        effective_actor_id = None
        effective_audit_action = "order_reservation_expired"
        outcome: ReleaseOutcome = "already_expired"
    else:
        effective_order_status = target_order_status
        effective_payment_status = target_payment_status
        effective_reservation_status = target_reservation_status
        effective_reason = cancellation_reason
        effective_actor_id = actor_user_id
        effective_audit_action = audit_action
        outcome = "released"

    # Step 4: Canonical lock #3 — SupplierOrders, InventoryReservations, and PaymentAttempts.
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

    if any(
        att.status
        in {
            PaymentAttemptStatus.CAPTURED,
            PaymentAttemptStatus.CAPTURE_ANOMALY,
            PaymentAttemptStatus.AUTHORIZED,
        }
        for att in locked_attempts
    ):
        return "not_cancellable"

    target_attempt_terminal = (
        PaymentAttemptStatus.EXPIRED
        if effective_reservation_status == ReservationStatus.EXPIRED
        else PaymentAttemptStatus.CANCELLED
    )
    for att in locked_attempts:
        if att.status in {
            PaymentAttemptStatus.INITIATED,
            PaymentAttemptStatus.PENDING_CUSTOMER_ACTION,
        }:
            att.status = target_attempt_terminal
            att.failure_code = (
                "order_expired"
                if target_attempt_terminal == PaymentAttemptStatus.EXPIRED
                else "order_cancelled_by_buyer"
            )
            att.failure_reason = effective_reason
            att.failed_at = now

    released_count = 0
    for res in locked_reservations:
        if res.status != ReservationStatus.ACTIVE:
            continue
        diamond = locked_diamonds.get(res.diamond_id)
        if diamond is not None:
            if diamond.quantity_reserved < res.quantity:
                raise RuntimeError(
                    f"Invariant breach: diamond {diamond.id} quantity_reserved ({diamond.quantity_reserved}) "
                    f"< reservation quantity ({res.quantity})."
                )
            diamond.quantity_reserved -= res.quantity
        res.status = effective_reservation_status
        res.released_at = now
        released_count += 1

    for sub in locked_subs:
        if sub.fulfilment_status == SupplierFulfilmentStatus.PENDING_PAYMENT:
            sub.fulfilment_status = SupplierFulfilmentStatus.CANCELLED
            sub.cancelled_at = now
            sub.cancellation_reason = effective_reason

    locked_order.order_status = effective_order_status
    if effective_payment_status is not None:
        locked_order.payment_status = effective_payment_status
    locked_order.cancelled_at = now
    locked_order.cancelled_by_user_id = effective_actor_id
    locked_order.cancellation_reason = effective_reason

    record_audit_event(
        db,
        actor_user_id=effective_actor_id,
        action=effective_audit_action,
        entity_type="order",
        entity_id=locked_order.id,
        details={
            "order_number": locked_order.order_number,
            "released_reservations": released_count,
            "reason": effective_reason,
        },
        ip_address=ip_address,
    )
    db.commit()
    return outcome


def expire_stale_order_reservations(
    db: Session,
    *,
    diamond_ids: list[uuid.UUID] | None = None,
    order_ids: list[uuid.UUID] | None = None,
    batch_limit: int = 100,
) -> int:
    """Release expired pending_payment parent orders inside an isolated short-lived DB session."""
    expired_count = 0
    now = datetime.now(UTC)

    with Session(bind=db.get_bind(), expire_on_commit=False) as cleanup_db:
        stmt = select(Order.id).where(
            Order.order_status == OrderStatus.PENDING_PAYMENT,
            Order.reservation_expires_at <= now,
        )
        if order_ids:
            stmt = stmt.where(Order.id.in_(order_ids))
        if diamond_ids:
            stmt = stmt.where(
                Order.id.in_(
                    select(InventoryReservation.order_id).where(
                        InventoryReservation.diamond_id.in_(diamond_ids),
                        InventoryReservation.status == ReservationStatus.ACTIVE,
                    )
                )
            )

        candidate_order_ids = list(
            cleanup_db.scalars(
                stmt.order_by(Order.reservation_expires_at.asc()).limit(batch_limit)
            ).all()
        )
        cleanup_db.rollback()

        for oid in candidate_order_ids:
            outcome = _release_reservations_for_order_under_canonical_locks(
                cleanup_db,
                order_id=oid,
                target_order_status=OrderStatus.CANCELLED,
                target_payment_status=OrderPaymentStatus.EXPIRED,
                target_reservation_status=ReservationStatus.EXPIRED,
                cancellation_reason="Order reservation window elapsed before payment capture.",
                actor_user_id=None,
                audit_action="order_reservation_expired",
                ip_address=None,
                require_expired_before=now,
            )
            if outcome == "released":
                expired_count += 1
            else:
                cleanup_db.rollback()
    return expired_count


def create_order(
    db: Session,
    *,
    buyer_user: User,
    payload: OrderCreateRequest,
    raw_idempotency_key: str,
    settings: Settings,
    ip_address: str | None = None,
) -> tuple[OrderOut, bool]:
    """Create a multi-supplier order with timed stock reservations and strict idempotency."""
    _require_customer_role(buyer_user)
    idempotency_key = _validate_idempotency_key(raw_idempotency_key)
    fingerprint = _compute_request_fingerprint(
        buyer_user_id=buyer_user.id,
        payload=payload,
    )

    buyer_business: BusinessAccount | None = None
    if payload.buyer_business_id is not None:
        buyer_business = _validate_b2b_buyer_access(
            db, user=buyer_user, business_id=payload.buyer_business_id
        )

    # Lock #0: serialize concurrent requests from the same buyer sharing this Idempotency-Key.
    _acquire_idempotency_advisory_lock(
        db, buyer_user_id=buyer_user.id, idempotency_key=idempotency_key
    )

    # Check replay / fingerprint conflict under advisory lock before expiry cleanup or inventory locks.
    existing_order = db.scalar(
        select(Order).where(
            Order.buyer_user_id == buyer_user.id,
            Order.idempotency_key == idempotency_key,
        )
    )
    if existing_order is not None:
        if existing_order.request_fingerprint != fingerprint:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key was already used with a different order request payload.",
            )
        if existing_order.buyer_business_id is not None:
            _validate_b2b_buyer_access(
                db, user=buyer_user, business_id=existing_order.buyer_business_id
            )
        return _to_order_out(db, order=_load_order_bundle(db, order_id=existing_order.id)), False

    target_diamond_ids = sorted({item.diamond_id for item in payload.items})

    # Reclaim elapsed holds in an isolated short-lived session before locking Diamonds in db.
    expire_stale_order_reservations(db, diamond_ids=target_diamond_ids)

    # Canonical Lock #1: Lock all Diamonds in ascending UUID order.
    diamond_rows = db.execute(
        select(Diamond, SupplierProfile, BusinessAccount)
        .join(SupplierProfile, SupplierProfile.id == Diamond.supplier_profile_id)
        .join(BusinessAccount, BusinessAccount.id == SupplierProfile.business_account_id)
        .where(Diamond.id.in_(target_diamond_ids))
        .order_by(Diamond.id.asc())
        .with_for_update(of=Diamond)
        .execution_options(populate_existing=True)
    ).all()

    diamonds_by_id: dict[uuid.UUID, tuple[Diamond, SupplierProfile, BusinessAccount]] = {
        d.id: (d, sp, biz) for d, sp, biz in diamond_rows
    }
    if len(diamonds_by_id) != len(target_diamond_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more diamond listings were not found.",
        )

    # Canonical Lock #2: Lock referenced quotations and their enquiries in deterministic ID order.
    quotation_ids = sorted(
        {item.quotation_id for item in payload.items if item.quotation_id is not None}
    )
    quotations_by_id: dict[uuid.UUID, DiamondQuotation] = {}
    enquiries_by_id: dict[uuid.UUID, DiamondEnquiry] = {}

    if quotation_ids:
        raw_quotes = list(
            db.scalars(
                select(DiamondQuotation)
                .where(DiamondQuotation.id.in_(quotation_ids))
                .order_by(DiamondQuotation.id.asc())
            ).all()
        )
        if len(raw_quotes) != len(quotation_ids):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more referenced quotations were not found.",
            )
        enquiry_ids = sorted({q.enquiry_id for q in raw_quotes})
        for enq in db.scalars(
            select(DiamondEnquiry)
            .where(DiamondEnquiry.id.in_(enquiry_ids))
            .order_by(DiamondEnquiry.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all():
            enquiries_by_id[enq.id] = enq
        # populate_existing=True refreshes quotation state loaded unlocked by raw_quotes above.
        for q in db.scalars(
            select(DiamondQuotation)
            .where(DiamondQuotation.id.in_(quotation_ids))
            .order_by(DiamondQuotation.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all():
            quotations_by_id[q.id] = q

        existing_quote_uses = set(
            db.scalars(
                select(OrderItem.quotation_id).where(
                    OrderItem.quotation_id.in_(quotation_ids)
                )
            ).all()
        )
        if existing_quote_uses:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Accepted quotation has already been converted into an order and cannot be reused.",
            )

    # Revalidate every item under lock & compute exact verified monetary totals.
    order_currency: str | None = None
    grouped_supplier_lines: dict[uuid.UUID, list[dict]] = {}

    for item in payload.items:
        diamond, supplier_profile, supplier_business = diamonds_by_id[item.diamond_id]

        if item.source_type == OrderItemSourceType.QUOTATION:
            assert item.quotation_id is not None
            quotation = quotations_by_id.get(item.quotation_id)
            if quotation is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Quotation not found.",
                )
            enquiry = enquiries_by_id.get(quotation.enquiry_id)
            if enquiry is None or enquiry.diamond_id != diamond.id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Quotation does not match the specified diamond listing.",
                )

            if buyer_business is not None:
                if enquiry.buyer_business_id != buyer_business.id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="This quotation belongs to a different buyer organization.",
                    )
            else:
                if enquiry.buyer_business_id is not None or enquiry.buyer_user_id != buyer_user.id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="You do not have permission to convert this quotation.",
                    )

            if (
                enquiry.status != EnquiryStatus.ACCEPTED
                or quotation.status != QuotationStatus.ACCEPTED
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Only an accepted enquiry and accepted quotation can be converted into an order.",
                )

            if item.quantity is not None and item.quantity != enquiry.requested_quantity:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Order quantity ({item.quantity}) must match accepted quotation "
                        f"quantity ({enquiry.requested_quantity})."
                    ),
                )
            requested_qty = enquiry.requested_quantity
            item_currency = quotation.currency
            unit_ppc = quotation.quoted_price_per_carat
            line_total = quotation.quoted_total_price
            unit_total = (line_total / Decimal(requested_qty)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if unit_total <= Decimal("0.00"):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Quotation unit total price rounds below supported currency precision (0.01).",
                )
            enquiry_id_val = enquiry.id
            quotation_id_val = quotation.id
        else:
            requested_qty = item.quantity or 1
            item_currency = diamond.currency
            if diamond.total_price <= Decimal("0"):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Diamond listing price must be greater than zero.",
                )
            unit_ppc = diamond.price_per_carat
            # Preserve exact supplier listing unit total (including supplier-overridden total_price).
            unit_total = diamond.total_price
            line_total = (unit_total * Decimal(requested_qty)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if line_total <= Decimal("0.00") or line_total > MAX_MONETARY_AMOUNT:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Order line total exceeds supported monetary precision.",
                )
            enquiry_id_val = None
            quotation_id_val = None

        _assert_diamond_eligible_for_trade(
            diamond=diamond,
            supplier_profile=supplier_profile,
            supplier_business=supplier_business,
            requested_quantity=requested_qty,
            missing_as_404=False,
        )

        if order_currency is None:
            order_currency = item_currency
        elif order_currency != item_currency:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="All items within a single order must share the same currency.",
            )

        grouped_supplier_lines.setdefault(supplier_profile.id, []).append(
            {
                "diamond": diamond,
                "source_type": item.source_type,
                "enquiry_id": enquiry_id_val,
                "quotation_id": quotation_id_val,
                "unit_ppc": unit_ppc,
                "unit_total": unit_total,
                "quantity": requested_qty,
                "line_total": line_total,
            }
        )

    assert order_currency is not None
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=settings.ORDER_RESERVATION_TTL_MINUTES)
    order_number = _generate_order_number()

    subtotal_amount = Decimal("0.00")

    order = Order(
        id=uuid.uuid4(),
        order_number=order_number,
        buyer_user_id=buyer_user.id,
        buyer_business_id=buyer_business.id if buyer_business else None,
        idempotency_key=idempotency_key,
        request_fingerprint=fingerprint,
        currency=order_currency,
        subtotal_amount=Decimal("0.01"),  # finalized below before flush
        tax_amount=Decimal("0.00"),
        total_amount=Decimal("0.01"),
        order_status=OrderStatus.PENDING_PAYMENT,
        payment_status=OrderPaymentStatus.UNPAID,
        shipping_snapshot=payload.shipping_address.model_dump(mode="json"),
        reservation_expires_at=expires_at,
    )

    sub_orders_to_create: list[SupplierOrder] = []
    order_items_to_create: list[OrderItem] = []
    reservations_to_create: list[InventoryReservation] = []

    for idx, sup_profile_id in enumerate(sorted(grouped_supplier_lines.keys()), start=1):
        lines = grouped_supplier_lines[sup_profile_id]
        commission_rate = finance_service.resolve_commission_rate_for_supplier(
            db, supplier_profile_id=sup_profile_id, settings=settings
        )
        gross = sum((l["line_total"] for l in lines), Decimal("0.00")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if gross <= Decimal("0.00") or gross > MAX_MONETARY_AMOUNT:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Supplier sub-order gross total exceeds supported monetary precision.",
            )
        commission_amt = (gross * commission_rate).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        supplier_net = gross - commission_amt
        subtotal_amount += gross

        sub_order_id = uuid.uuid4()
        sub_order = SupplierOrder(
            id=sub_order_id,
            sub_order_number=_generate_sub_order_number(order_number, idx),
            order_id=order.id,
            supplier_profile_id=sup_profile_id,
            fulfilment_status=SupplierFulfilmentStatus.PENDING_PAYMENT,
            currency=order_currency,
            gross_amount=gross,
            commission_rate=commission_rate,
            commission_amount=commission_amt,
            supplier_net_amount=supplier_net,
        )
        sub_orders_to_create.append(sub_order)

        remaining_comm = commission_amt
        for line_idx, l in enumerate(lines):
            diamond = l["diamond"]
            line_total = l["line_total"]
            if line_idx == len(lines) - 1:
                item_comm = min(line_total, max(Decimal("0.00"), remaining_comm))
            else:
                item_comm = min(
                    line_total,
                    min(
                        remaining_comm,
                        (line_total * commission_rate).quantize(
                            Decimal("0.01"), rounding=ROUND_HALF_UP
                        ),
                    ),
                )
            remaining_comm -= item_comm
            item_net = line_total - item_comm

            order_item_id = uuid.uuid4()
            order_items_to_create.append(
                OrderItem(
                    id=order_item_id,
                    order_id=order.id,
                    supplier_order_id=sub_order_id,
                    diamond_id=diamond.id,
                    source_type=l["source_type"],
                    enquiry_id=l["enquiry_id"],
                    quotation_id=l["quotation_id"],
                    sku_snapshot=diamond.sku,
                    title_snapshot=diamond.title,
                    origin_type_snapshot=diamond.origin_type.value,
                    shape_snapshot=diamond.shape.value,
                    carat_snapshot=diamond.carat,
                    color_snapshot=diamond.color.value,
                    clarity_snapshot=diamond.clarity.value,
                    currency=order_currency,
                    unit_price_per_carat=l["unit_ppc"],
                    unit_total_price=l["unit_total"],
                    quantity=l["quantity"],
                    line_total=line_total,
                    commission_rate=commission_rate,
                    commission_amount=item_comm,
                    supplier_net_amount=item_net,
                )
            )
            reservations_to_create.append(
                InventoryReservation(
                    id=uuid.uuid4(),
                    diamond_id=diamond.id,
                    order_id=order.id,
                    order_item_id=order_item_id,
                    quantity=l["quantity"],
                    status=ReservationStatus.ACTIVE,
                    expires_at=expires_at,
                )
            )
            diamond.quantity_reserved += l["quantity"]

    if subtotal_amount <= Decimal("0.00") or subtotal_amount > MAX_MONETARY_AMOUNT:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Order total exceeds supported monetary precision.",
        )

    order.subtotal_amount = subtotal_amount
    order.tax_amount = Decimal("0.00")
    order.total_amount = subtotal_amount

    try:
        db.add(order)
        db.flush()
        db.add_all(sub_orders_to_create)
        db.flush()
        db.add_all(order_items_to_create)
        db.flush()
        db.add_all(reservations_to_create)

        record_audit_event(
            db,
            actor_user_id=buyer_user.id,
            action="order_created",
            entity_type="order",
            entity_id=order.id,
            details={
                "order_number": order.order_number,
                "supplier_count": len(sub_orders_to_create),
                "total_amount": str(order.total_amount),
                "currency": order.currency,
                "buyer_business_id": str(buyer_business.id) if buyer_business else None,
            },
            ip_address=ip_address,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        err_text = str(getattr(exc, "orig", exc))
        if "uq_order_item_quotation_once" in err_text:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Accepted quotation has already been converted into an order.",
            ) from exc
        if "uq_order_buyer_idempotency_key" in err_text:
            replay = db.scalar(
                select(Order).where(
                    Order.buyer_user_id == buyer_user.id,
                    Order.idempotency_key == idempotency_key,
                )
            )
            if replay is not None:
                if replay.request_fingerprint != fingerprint:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Idempotency-Key was already used with a different order request payload.",
                    ) from exc
                return (
                    _to_order_out(db, order=_load_order_bundle(db, order_id=replay.id)),
                    False,
                )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order could not be completed due to a conflicting inventory or constraint state.",
        ) from exc

    notification_service.emit_notification_and_email(
        db,
        user_id=buyer_user.id,
        event_type="order_created",
        title=f"Order {order.order_number} Created",
        message=f"Your order {order.order_number} for {order.total_amount} {order.currency} has been created.",
        idempotency_key=f"order_created:{order.id}",
        settings=settings,
        entity_type="order",
        entity_id=order.id,
        action_url=f"/orders/{order.id}",
    )
    db.commit()

    return _to_order_out(db, order=_load_order_bundle(db, order_id=order.id)), True


def list_buyer_orders(
    db: Session,
    *,
    buyer_user: User,
    order_status: OrderStatus | None = None,
    buyer_business_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> OrderListResponse:
    """List personal and verified B2B buyer orders with pagination."""
    _require_customer_role(buyer_user)

    if buyer_business_id is not None:
        _validate_b2b_buyer_access(db, user=buyer_user, business_id=buyer_business_id)
        ownership_filter = Order.buyer_business_id == buyer_business_id
    else:
        active_b2b_ids = list(
            db.scalars(
                select(BusinessMembership.business_account_id)
                .join(
                    BusinessAccount,
                    BusinessAccount.id == BusinessMembership.business_account_id,
                )
                .where(
                    BusinessMembership.user_id == buyer_user.id,
                    BusinessMembership.status == MembershipStatus.ACTIVE,
                    BusinessAccount.is_active.is_(True),
                    BusinessAccount.account_type == BusinessType.B2B_BUYER,
                    BusinessAccount.onboarding_status == OnboardingStatus.APPROVED,
                )
            ).all()
        )
        personal_cond = and_(
            Order.buyer_business_id.is_(None),
            Order.buyer_user_id == buyer_user.id,
        )
        ownership_filter = (
            or_(personal_cond, Order.buyer_business_id.in_(active_b2b_ids))
            if active_b2b_ids
            else personal_cond
        )

    # Reconcile any elapsed pending_payment orders in buyer's visible scope before counting/listing.
    now = datetime.now(UTC)
    expired_ids = list(
        db.scalars(
            select(Order.id)
            .where(
                ownership_filter,
                Order.order_status == OrderStatus.PENDING_PAYMENT,
                Order.reservation_expires_at <= now,
            )
            .order_by(Order.reservation_expires_at.asc())
            .limit(100)
        ).all()
    )
    if expired_ids and expire_stale_order_reservations(db, order_ids=expired_ids) > 0:
        db.expire_all()

    filters = [ownership_filter]
    if order_status is not None:
        filters.append(Order.order_status == order_status)

    total = int(db.scalar(select(func.count(Order.id)).where(*filters)) or 0)
    total_pages = max(1, math.ceil(total / page_size))

    supplier_count_sq = (
        select(func.count(SupplierOrder.id))
        .where(SupplierOrder.order_id == Order.id)
        .correlate(Order)
        .scalar_subquery()
    )
    item_count_sq = (
        select(func.count(OrderItem.id))
        .where(OrderItem.order_id == Order.id)
        .correlate(Order)
        .scalar_subquery()
    )

    rows = db.execute(
        select(
            Order,
            User,
            BusinessAccount,
            supplier_count_sq.label("supplier_count"),
            item_count_sq.label("item_count"),
        )
        .join(User, User.id == Order.buyer_user_id)
        .outerjoin(BusinessAccount, BusinessAccount.id == Order.buyer_business_id)
        .where(*filters)
        .order_by(Order.created_at.desc(), Order.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    items = []
    for order, buyer_row, biz_row, supplier_count, item_count in rows:
        if biz_row is not None:
            buyer_kind = "b2b_buyer"
            buyer_display_name = biz_row.trade_name or biz_row.legal_name
        else:
            buyer_kind = "collector"
            buyer_display_name = buyer_row.full_name
        items.append(
            OrderSummaryOut(
                id=order.id,
                order_number=order.order_number,
                buyer_business_id=order.buyer_business_id,
                buyer_kind=buyer_kind,
                buyer_display_name=buyer_display_name,
                currency=order.currency,
                subtotal_amount=order.subtotal_amount,
                tax_amount=order.tax_amount,
                total_amount=order.total_amount,
                order_status=order.order_status,
                payment_status=order.payment_status,
                supplier_count=int(supplier_count or 0),
                item_count=int(item_count or 0),
                reservation_expires_at=order.reservation_expires_at,
                created_at=order.created_at,
                updated_at=order.updated_at,
            )
        )

    return OrderListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_buyer_order_detail(
    db: Session,
    *,
    order_id: uuid.UUID,
    buyer_user: User,
) -> OrderOut:
    """Return full buyer order detail after verifying personal or B2B access and reconciling expiry."""
    _require_customer_role(buyer_user)
    order = _load_order_bundle(db, order_id=order_id)
    _verify_order_buyer_access(db, order=order, user=buyer_user)

    if (
        order.order_status == OrderStatus.PENDING_PAYMENT
        and _ensure_utc(order.reservation_expires_at) <= datetime.now(UTC)
    ):
        if expire_stale_order_reservations(db, order_ids=[order.id]) > 0:
            db.expire_all()
            order = _load_order_bundle(db, order_id=order_id)

    return _to_order_out(db, order=order)


def cancel_unpaid_order(
    db: Session,
    *,
    order_id: uuid.UUID,
    buyer_user: User,
    reason: str,
    ip_address: str | None = None,
) -> OrderOut:
    """Cancel a non-expired pending_payment unpaid order and release active reservations once."""
    _require_customer_role(buyer_user)
    order = _load_order_bundle(db, order_id=order_id)
    _verify_order_buyer_access(db, order=order, user=buyer_user)

    if order.order_status != OrderStatus.PENDING_PAYMENT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only unpaid pending_payment orders can be cancelled here (current status: {order.order_status.value}).",
        )

    if order.payment_status not in (
        OrderPaymentStatus.UNPAID,
        OrderPaymentStatus.PAYMENT_PENDING,
        OrderPaymentStatus.FAILED,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Order payment state '{order.payment_status.value}' cannot be cancelled as an unpaid order.",
        )

    outcome = _release_reservations_for_order_under_canonical_locks(
        db,
        order_id=order.id,
        target_order_status=OrderStatus.CANCELLED,
        target_payment_status=None,
        target_reservation_status=ReservationStatus.RELEASED,
        cancellation_reason=reason,
        actor_user_id=buyer_user.id,
        audit_action="order_unpaid_cancelled_by_buyer",
        ip_address=ip_address,
        require_expired_before=None,
        reject_if_expired=True,
    )
    if outcome == "already_expired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order reservation window has already expired and cannot be manually cancelled.",
        )
    if outcome != "released":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Order state changed concurrently and could not be cancelled.",
        )

    return _to_order_out(db, order=_load_order_bundle(db, order_id=order.id))


# --- Supplier Fulfilment & Admin Order Management ---

_ALLOWED_FULFILMENT_TRANSITIONS: dict[
    SupplierFulfilmentStatus, set[SupplierFulfilmentStatus]
] = {
    SupplierFulfilmentStatus.AWAITING_CONFIRMATION: {
        SupplierFulfilmentStatus.CONFIRMED
    },
    SupplierFulfilmentStatus.CONFIRMED: {SupplierFulfilmentStatus.PACKED},
    SupplierFulfilmentStatus.PACKED: {SupplierFulfilmentStatus.SHIPPED},
    SupplierFulfilmentStatus.SHIPPED: {SupplierFulfilmentStatus.DELIVERED},
    SupplierFulfilmentStatus.DELIVERED: {SupplierFulfilmentStatus.COMPLETED},
}


def _to_supplier_sub_order_out(
    db: Session, *, sub: SupplierOrder, order: Order
) -> "SupplierSubOrderOut":
    from app.schemas.order import SupplierSubOrderOut

    buyer_user = order.buyer_user or db.get(User, order.buyer_user_id)
    buyer_business = order.buyer_business or (
        db.get(BusinessAccount, order.buyer_business_id)
        if order.buyer_business_id
        else None
    )
    if buyer_business is not None:
        buyer_kind = "b2b_buyer"
        buyer_display_name = buyer_business.trade_name or buyer_business.legal_name
    else:
        buyer_kind = "collector"
        buyer_display_name = buyer_user.full_name if buyer_user else "Collector"

    res_by_item = {r.order_item_id: r for r in order.reservations}
    sub_items = [it for it in order.items if it.supplier_order_id == sub.id]
    return SupplierSubOrderOut(
        id=sub.id,
        sub_order_number=sub.sub_order_number,
        order_id=order.id,
        order_number=order.order_number,
        order_status=order.order_status,
        payment_status=order.payment_status,
        buyer_display_name=buyer_display_name,
        buyer_kind=buyer_kind,
        fulfilment_status=sub.fulfilment_status,
        currency=sub.currency,
        gross_amount=sub.gross_amount,
        commission_rate=sub.commission_rate,
        commission_amount=sub.commission_amount,
        supplier_net_amount=sub.supplier_net_amount,
        shipping_snapshot=order.shipping_snapshot,
        tracking_number=sub.tracking_number,
        carrier_name=sub.carrier_name,
        fulfilment_notes=sub.fulfilment_notes,
        confirmed_at=sub.confirmed_at,
        packed_at=sub.packed_at,
        shipped_at=sub.shipped_at,
        delivered_at=sub.delivered_at,
        completed_at=sub.completed_at,
        cancelled_at=sub.cancelled_at,
        cancellation_reason=sub.cancellation_reason,
        created_at=sub.created_at,
        updated_at=sub.updated_at,
        items=[
            OrderItemOut(
                id=it.id,
                supplier_order_id=it.supplier_order_id,
                diamond_id=it.diamond_id,
                source_type=it.source_type,
                enquiry_id=it.enquiry_id,
                quotation_id=it.quotation_id,
                sku_snapshot=it.sku_snapshot,
                title_snapshot=it.title_snapshot,
                origin_type_snapshot=it.origin_type_snapshot,
                shape_snapshot=it.shape_snapshot,
                carat_snapshot=it.carat_snapshot,
                color_snapshot=it.color_snapshot,
                clarity_snapshot=it.clarity_snapshot,
                currency=it.currency,
                unit_price_per_carat=it.unit_price_per_carat,
                unit_total_price=it.unit_total_price,
                quantity=it.quantity,
                line_total=it.line_total,
                reservation_status=(
                    res_by_item[it.id].status if it.id in res_by_item else None
                ),
                reservation_expires_at=(
                    res_by_item[it.id].expires_at if it.id in res_by_item else None
                ),
            )
            for it in sub_items
        ],
    )


def list_supplier_orders(
    db: Session,
    *,
    supplier_profile: SupplierProfile,
    fulfilment_status: SupplierFulfilmentStatus | None = None,
    page: int = 1,
    page_size: int = 20,
):
    """List paginated supplier-scoped sub-orders with strict tenant isolation."""
    from app.schemas.order import SupplierSubOrderListResponse

    filters = [SupplierOrder.supplier_profile_id == supplier_profile.id]
    if fulfilment_status is not None:
        filters.append(SupplierOrder.fulfilment_status == fulfilment_status)

    total = int(
        db.scalar(select(func.count(SupplierOrder.id)).where(*filters)) or 0
    )
    total_pages = max(1, math.ceil(total / page_size))

    subs = list(
        db.scalars(
            select(SupplierOrder)
            .where(*filters)
            .order_by(SupplierOrder.created_at.desc(), SupplierOrder.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    order_ids = sorted({s.order_id for s in subs})
    order_map = (
        {o.id: _load_order_bundle(db, order_id=o.id) for o in db.scalars(select(Order).where(Order.id.in_(order_ids))).all()}
        if order_ids
        else {}
    )
    return SupplierSubOrderListResponse(
        items=[
            _to_supplier_sub_order_out(db, sub=s, order=order_map[s.order_id])
            for s in subs
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_supplier_order_detail(
    db: Session,
    *,
    supplier_profile: SupplierProfile,
    sub_order_id: uuid.UUID,
):
    sub = db.scalar(
        select(SupplierOrder).where(
            SupplierOrder.id == sub_order_id,
            SupplierOrder.supplier_profile_id == supplier_profile.id,
        )
    )
    if sub is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier sub-order not found.",
        )
    order = _load_order_bundle(db, order_id=sub.order_id)
    return _to_supplier_sub_order_out(db, sub=sub, order=order)


def advance_supplier_order_fulfilment(
    db: Session,
    *,
    supplier_profile: SupplierProfile,
    sub_order_id: uuid.UUID,
    actor_user: User,
    target_status: SupplierFulfilmentStatus,
    carrier_name: str | None = None,
    tracking_number: str | None = None,
    fulfilment_notes: str | None = None,
    ip_address: str | None = None,
):
    """Advance one supplier sub-order safely under canonical locks and roll up parent Order status."""
    pre_sub = db.scalar(
        select(SupplierOrder).where(
            SupplierOrder.id == sub_order_id,
            SupplierOrder.supplier_profile_id == supplier_profile.id,
        )
    )
    if pre_sub is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier sub-order not found.",
        )

    # Canonical Lock #1/#2: Order -> SupplierOrders (id ASC)
    locked_order = db.scalar(
        select(Order)
        .where(Order.id == pre_sub.order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    locked_subs = list(
        db.scalars(
            select(SupplierOrder)
            .where(SupplierOrder.order_id == pre_sub.order_id)
            .order_by(SupplierOrder.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )
    target_sub = next((s for s in locked_subs if s.id == sub_order_id), None)
    if locked_order is None or target_sub is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Order not found."
        )

    if locked_order.payment_status != OrderPaymentStatus.CAPTURED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot fulfil supplier sub-order before payment is captured.",
        )
    if locked_order.order_status in {
        OrderStatus.CANCELLED,
        OrderStatus.REQUIRES_REFUND,
    }:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot fulfil cancelled or refund-pending orders.",
        )

    allowed_targets = _ALLOWED_FULFILMENT_TRANSITIONS.get(
        target_sub.fulfilment_status, set()
    )
    if target_status not in allowed_targets:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot transition fulfilment from '{target_sub.fulfilment_status.value}' to '{target_status.value}'.",
        )

    now = datetime.now(UTC)
    if target_status == SupplierFulfilmentStatus.CONFIRMED:
        target_sub.confirmed_at = now
    elif target_status == SupplierFulfilmentStatus.PACKED:
        target_sub.packed_at = now
    elif target_status == SupplierFulfilmentStatus.SHIPPED:
        eff_carrier = carrier_name or target_sub.carrier_name
        eff_tracking = tracking_number or target_sub.tracking_number
        if not eff_carrier or not eff_tracking:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="carrier_name and tracking_number are required when marking sub-order as shipped.",
            )
        target_sub.carrier_name = eff_carrier
        target_sub.tracking_number = eff_tracking
        target_sub.shipped_at = now
    elif target_status == SupplierFulfilmentStatus.DELIVERED:
        target_sub.delivered_at = now
    elif target_status == SupplierFulfilmentStatus.COMPLETED:
        target_sub.completed_at = now

    if fulfilment_notes is not None:
        target_sub.fulfilment_notes = fulfilment_notes

    target_sub.fulfilment_status = target_status

    # Roll up parent OrderStatus based on all non-cancelled supplier sub-orders
    active_subs = [
        s for s in locked_subs if s.fulfilment_status != SupplierFulfilmentStatus.CANCELLED
    ]
    if active_subs and all(
        s.fulfilment_status == SupplierFulfilmentStatus.COMPLETED for s in active_subs
    ):
        locked_order.order_status = OrderStatus.COMPLETED
        locked_order.completed_at = now
    elif active_subs and all(
        s.fulfilment_status
        in {SupplierFulfilmentStatus.DELIVERED, SupplierFulfilmentStatus.COMPLETED}
        for s in active_subs
    ):
        locked_order.order_status = OrderStatus.FULFILLED
    elif any(
        s.fulfilment_status
        in {
            SupplierFulfilmentStatus.PACKED,
            SupplierFulfilmentStatus.SHIPPED,
            SupplierFulfilmentStatus.DELIVERED,
            SupplierFulfilmentStatus.COMPLETED,
        }
        for s in active_subs
    ):
        locked_order.order_status = OrderStatus.PARTIALLY_FULFILLED

    record_audit_event(
        db,
        actor_user_id=actor_user.id,
        action="supplier_order_fulfilment_updated",
        entity_type="order",
        entity_id=locked_order.id,
        details={
            "supplier_order_id": str(target_sub.id),
            "sub_order_number": target_sub.sub_order_number,
            "new_status": target_status.value,
            "carrier_name": target_sub.carrier_name,
            "tracking_number": target_sub.tracking_number,
        },
        ip_address=ip_address,
    )
    db.commit()
    notification_service.emit_notification_and_email(
        db,
        user_id=locked_order.buyer_user_id,
        event_type="order_fulfilment_updated",
        title=f"Order {locked_order.order_number}: {target_status.value.title()}",
        message=f"Sub-order {target_sub.sub_order_number} updated to {target_status.value}.",
        idempotency_key=f"fulfilment:{target_sub.id}:{target_status.value}",
        settings=get_settings(),
        entity_type="order",
        entity_id=locked_order.id,
        action_url=f"/orders/{locked_order.id}",
    )
    db.commit()
    return _to_supplier_sub_order_out(
        db, sub=target_sub, order=_load_order_bundle(db, order_id=locked_order.id)
    )


def list_orders_for_admin(
    db: Session,
    *,
    order_status: OrderStatus | None = None,
    payment_status: OrderPaymentStatus | None = None,
    page: int = 1,
    page_size: int = 20,
) -> OrderListResponse:
    """List platform-wide orders with filterable status and deterministic pagination for Admin."""
    filters = []
    if order_status is not None:
        filters.append(Order.order_status == order_status)
    if payment_status is not None:
        filters.append(Order.payment_status == payment_status)

    total = int(db.scalar(select(func.count(Order.id)).where(*filters)) or 0)
    total_pages = max(1, math.ceil(total / page_size))
    orders = list(
        db.scalars(
            select(Order)
            .where(*filters)
            .order_by(Order.created_at.desc(), Order.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )

    items: list[OrderSummaryOut] = []
    for order in orders:
        sub_count = db.scalar(
            select(func.count(SupplierOrder.id)).where(
                SupplierOrder.order_id == order.id
            )
        )
        item_count = db.scalar(
            select(func.coalesce(func.sum(OrderItem.quantity), 0)).where(
                OrderItem.order_id == order.id
            )
        )
        buyer_user = db.get(User, order.buyer_user_id)
        buyer_business = (
            db.get(BusinessAccount, order.buyer_business_id)
            if order.buyer_business_id
            else None
        )
        if buyer_business is not None:
            buyer_kind = "b2b_buyer"
            buyer_display_name = buyer_business.trade_name or buyer_business.legal_name
        else:
            buyer_kind = "collector"
            buyer_display_name = buyer_user.full_name if buyer_user else "Collector"

        items.append(
            OrderSummaryOut(
                id=order.id,
                order_number=order.order_number,
                buyer_business_id=order.buyer_business_id,
                buyer_kind=buyer_kind,
                buyer_display_name=buyer_display_name,
                currency=order.currency,
                subtotal_amount=order.subtotal_amount,
                tax_amount=order.tax_amount,
                total_amount=order.total_amount,
                order_status=order.order_status,
                payment_status=order.payment_status,
                supplier_count=int(sub_count or 0),
                item_count=int(item_count or 0),
                reservation_expires_at=order.reservation_expires_at,
                created_at=order.created_at,
                updated_at=order.updated_at,
            )
        )
    return OrderListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_order_detail_for_admin(db: Session, *, order_id: uuid.UUID) -> OrderOut:
    return _to_order_out(db, order=_load_order_bundle(db, order_id=order_id))
