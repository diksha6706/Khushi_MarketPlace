"""Stage 5.2.3 Double-Entry Ledger, Commission Engine, and Supplier Settlement service."""

from datetime import UTC, datetime
from decimal import Decimal, ROUND_HALF_UP
import math
import uuid

from fastapi import HTTPException, status
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings, get_settings
from app.models.finance import (
    CommissionConfig,
    CommissionScope,
    LedgerAccount,
    LedgerAccountType,
    LedgerEntry,
    LedgerEntrySide,
    LedgerTransaction,
    LedgerTransactionType,
    SettlementBatch,
    SettlementLineItem,
    SettlementStatus,
)
from app.models.order import (
    Order,
    OrderPaymentStatus,
    OrderStatus,
    SupplierFulfilmentStatus,
    SupplierOrder,
)
from app.models.payment import PaymentRefund, PaymentRefundStatus
from app.models.supplier import SupplierProfile
from app.models.user import PlatformRole, User
from app.schemas.finance import (
    CommissionConfigOut,
    CommissionConfigUpsertRequest,
    CommissionReportRowOut,
    EligibleSupplierOrderOut,
    FinancialReconciliationReportOut,
    LedgerAccountBalanceOut,
    LedgerEntryOut,
    LedgerTransactionListResponse,
    LedgerTransactionOut,
    SettlementBatchCreateRequest,
    SettlementBatchListResponse,
    SettlementBatchOut,
    SettlementLineItemOut,
    SettlementProcessRequest,
    SupplierEarningsSummaryOut,
)
from app.services import notification_service
from app.services.audit_service import record_audit_event

_ZERO = Decimal("0.00")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _generate_batch_number() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    suffix = uuid.uuid4().hex[:6].upper()
    return f"KH-SET-{stamp}-{suffix}"


def _validate_idempotency_key(raw_key: str) -> str:
    cleaned = (raw_key or "").strip()
    if len(cleaned) < 8 or len(cleaned) > 128:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Idempotency-Key must be between 8 and 128 characters.",
        )
    return cleaned


def resolve_commission_rate_for_supplier(
    db: Session,
    *,
    supplier_profile_id: uuid.UUID,
    settings: Settings,
) -> Decimal:
    """Resolve effective active rate (supplier override -> platform default -> config default)."""
    override_rate = db.scalar(
        select(CommissionConfig.commission_rate)
        .where(
            CommissionConfig.scope == CommissionScope.SUPPLIER_OVERRIDE,
            CommissionConfig.supplier_profile_id == supplier_profile_id,
            CommissionConfig.is_active.is_(True),
        )
        .order_by(CommissionConfig.effective_from.desc())
    )
    if override_rate is not None:
        return override_rate

    platform_rate = db.scalar(
        select(CommissionConfig.commission_rate)
        .where(
            CommissionConfig.scope == CommissionScope.PLATFORM_DEFAULT,
            CommissionConfig.is_active.is_(True),
        )
        .order_by(CommissionConfig.effective_from.desc())
    )
    if platform_rate is not None:
        return platform_rate

    return settings.DEFAULT_COMMISSION_RATE


def _get_or_create_ledger_account(
    db: Session,
    *,
    code: str,
    name: str,
    account_type: LedgerAccountType,
    currency: str,
    supplier_profile_id: uuid.UUID | None = None,
) -> LedgerAccount:
    norm_currency = currency.strip().upper()
    existing = db.scalar(
        select(LedgerAccount).where(LedgerAccount.code == code)
    )
    if existing is not None:
        return existing

    acc = LedgerAccount(
        id=uuid.uuid4(),
        code=code,
        name=name,
        account_type=account_type,
        supplier_profile_id=supplier_profile_id,
        currency=norm_currency,
        is_active=True,
    )
    try:
        with db.begin_nested():
            db.add(acc)
            db.flush()
        return acc
    except IntegrityError:
        fetched = db.scalar(select(LedgerAccount).where(LedgerAccount.code == code))
        if fetched is None:
            raise
        return fetched


def get_platform_account(
    db: Session,
    *,
    account_type: LedgerAccountType,
    currency: str,
) -> LedgerAccount:
    """Resolve or lazily initialize a platform-level ledger account for a currency."""
    norm_currency = currency.strip().upper()
    if account_type == LedgerAccountType.ASSET_CASH_CLEARING:
        return _get_or_create_ledger_account(
            db,
            code=f"ASSET:CASH_CLEARING:{norm_currency}",
            name=f"Platform Cash Clearing ({norm_currency})",
            account_type=LedgerAccountType.ASSET_CASH_CLEARING,
            currency=norm_currency,
        )
    if account_type == LedgerAccountType.REVENUE_PLATFORM_COMMISSION:
        return _get_or_create_ledger_account(
            db,
            code=f"REV:COMMISSION:{norm_currency}",
            name=f"Platform Commission Revenue ({norm_currency})",
            account_type=LedgerAccountType.REVENUE_PLATFORM_COMMISSION,
            currency=norm_currency,
        )
    if account_type == LedgerAccountType.CONTRA_REFUND_CLEARING:
        return _get_or_create_ledger_account(
            db,
            code=f"CONTRA:REFUND_CLEARING:{norm_currency}",
            name=f"Platform Refund Clearing ({norm_currency})",
            account_type=LedgerAccountType.CONTRA_REFUND_CLEARING,
            currency=norm_currency,
        )
    raise ValueError(f"Unsupported platform ledger account type: {account_type}")


def get_supplier_payable_account(
    db: Session,
    *,
    supplier_profile_id: uuid.UUID,
    currency: str,
) -> LedgerAccount:
    """Resolve or lazily initialize the supplier payable liability account."""
    norm_currency = currency.strip().upper()
    return _get_or_create_ledger_account(
        db,
        code=f"LIAB:SUPPLIER_PAYABLE:{supplier_profile_id}:{norm_currency}",
        name=f"Supplier Payable ({supplier_profile_id} {norm_currency})",
        account_type=LedgerAccountType.LIABILITY_SUPPLIER_PAYABLE,
        supplier_profile_id=supplier_profile_id,
        currency=norm_currency,
    )


def post_balanced_ledger_transaction(
    db: Session,
    *,
    transaction_type: LedgerTransactionType,
    reference_type: str,
    reference_id: uuid.UUID,
    idempotency_key: str,
    currency: str,
    description: str,
    entries: list[dict],
    reversal_of_transaction_id: uuid.UUID | None = None,
    created_by_user_id: uuid.UUID | None = None,
) -> LedgerTransaction:
    """Post an immutable balanced double-entry journal idempotently inside the active tx."""
    existing = db.scalar(
        select(LedgerTransaction).where(
            LedgerTransaction.idempotency_key == idempotency_key
        )
    )
    if existing is not None:
        return existing

    norm_currency = currency.strip().upper()
    if len(entries) < 2:
        raise ValueError("Double-entry ledger transaction requires at least 2 entries.")

    total_debits = _ZERO
    total_credits = _ZERO
    entry_rows: list[LedgerEntry] = []

    tx_id = uuid.uuid4()
    for line in entries:
        side: LedgerEntrySide = line["entry_side"]
        amount = _q2(Decimal(line["amount"]))
        if amount <= _ZERO:
            raise ValueError("Ledger entry amount must be strictly positive.")
        account: LedgerAccount = line["account"]
        if account.currency != norm_currency:
            raise ValueError(
                f"Currency mismatch between tx ({norm_currency}) and account ({account.currency})."
            )
        if side == LedgerEntrySide.DEBIT:
            total_debits += amount
        else:
            total_credits += amount

        entry_rows.append(
            LedgerEntry(
                id=uuid.uuid4(),
                ledger_transaction_id=tx_id,
                ledger_account_id=account.id,
                entry_side=side,
                amount=amount,
                currency=norm_currency,
                order_id=line.get("order_id"),
                supplier_order_id=line.get("supplier_order_id"),
                supplier_profile_id=line.get("supplier_profile_id"),
                payment_attempt_id=line.get("payment_attempt_id"),
                payment_refund_id=line.get("payment_refund_id"),
                settlement_batch_id=line.get("settlement_batch_id"),
            )
        )

    if total_debits <= _ZERO or total_debits != total_credits:
        raise ValueError(
            f"Unbalanced ledger transaction: debits={total_debits}, credits={total_credits}."
        )

    tx = LedgerTransaction(
        id=tx_id,
        transaction_type=transaction_type,
        reference_type=reference_type,
        reference_id=reference_id,
        idempotency_key=idempotency_key,
        currency=norm_currency,
        description=description,
        reversal_of_transaction_id=reversal_of_transaction_id,
        created_by_user_id=created_by_user_id,
        posted_at=datetime.now(UTC),
    )
    db.add(tx)
    db.flush()
    for row in entry_rows:
        db.add(row)
    db.flush()
    return tx


def post_capture_ledger_entries_under_locks(
    db: Session,
    *,
    locked_order: Order,
    locked_subs: list[SupplierOrder],
    payment_attempt_id: uuid.UUID,
    captured_amount: Decimal,
    actor_user_id: uuid.UUID | None = None,
) -> LedgerTransaction:
    """Post balanced capture + commission + supplier payable entries atomically on capture."""
    currency = locked_order.currency.upper()
    cash_acc = get_platform_account(
        db, account_type=LedgerAccountType.ASSET_CASH_CLEARING, currency=currency
    )
    comm_acc = get_platform_account(
        db, account_type=LedgerAccountType.REVENUE_PLATFORM_COMMISSION, currency=currency
    )

    lines: list[dict] = [
        {
            "account": cash_acc,
            "entry_side": LedgerEntrySide.DEBIT,
            "amount": _q2(captured_amount),
            "order_id": locked_order.id,
            "payment_attempt_id": payment_attempt_id,
        }
    ]
    total_allocated = _ZERO
    for sub in sorted(locked_subs, key=lambda s: s.id):
        if sub.commission_amount > _ZERO:
            lines.append(
                {
                    "account": comm_acc,
                    "entry_side": LedgerEntrySide.CREDIT,
                    "amount": sub.commission_amount,
                    "order_id": locked_order.id,
                    "supplier_order_id": sub.id,
                    "supplier_profile_id": sub.supplier_profile_id,
                    "payment_attempt_id": payment_attempt_id,
                }
            )
            total_allocated += sub.commission_amount
        if sub.supplier_net_amount > _ZERO:
            sup_acc = get_supplier_payable_account(
                db, supplier_profile_id=sub.supplier_profile_id, currency=currency
            )
            lines.append(
                {
                    "account": sup_acc,
                    "entry_side": LedgerEntrySide.CREDIT,
                    "amount": sub.supplier_net_amount,
                    "order_id": locked_order.id,
                    "supplier_order_id": sub.id,
                    "supplier_profile_id": sub.supplier_profile_id,
                    "payment_attempt_id": payment_attempt_id,
                }
            )
            total_allocated += sub.supplier_net_amount

    # Remainder (if tax_amount > 0 in future policies) balances to refund/tax clearing
    diff = _q2(captured_amount) - total_allocated
    if diff > _ZERO:
        clearing_acc = get_platform_account(
            db, account_type=LedgerAccountType.CONTRA_REFUND_CLEARING, currency=currency
        )
        lines.append(
            {
                "account": clearing_acc,
                "entry_side": LedgerEntrySide.CREDIT,
                "amount": diff,
                "order_id": locked_order.id,
                "payment_attempt_id": payment_attempt_id,
            }
        )

    return post_balanced_ledger_transaction(
        db,
        transaction_type=LedgerTransactionType.PAYMENT_CAPTURE,
        reference_type="payment_attempt",
        reference_id=payment_attempt_id,
        idempotency_key=f"ledger:capture:{payment_attempt_id}",
        currency=currency,
        description=f"Captured payment recognition for order {locked_order.order_number}",
        entries=lines,
        created_by_user_id=actor_user_id,
    )


def post_anomaly_cash_receipt_under_locks(
    db: Session,
    *,
    order: Order,
    payment_attempt_id: uuid.UUID,
    captured_amount: Decimal,
    currency: str,
    reason: str,
    actor_user_id: uuid.UUID | None = None,
) -> LedgerTransaction:
    """Record late/anomaly captured cash strictly into refund clearing without crediting supplier payable."""
    norm_currency = currency.strip().upper()
    cash_acc = get_platform_account(
        db, account_type=LedgerAccountType.ASSET_CASH_CLEARING, currency=norm_currency
    )
    refund_clear_acc = get_platform_account(
        db, account_type=LedgerAccountType.CONTRA_REFUND_CLEARING, currency=norm_currency
    )
    return post_balanced_ledger_transaction(
        db,
        transaction_type=LedgerTransactionType.PAYMENT_CAPTURE,
        reference_type="payment_attempt_anomaly",
        reference_id=payment_attempt_id,
        idempotency_key=f"ledger:capture_anomaly:{payment_attempt_id}",
        currency=norm_currency,
        description=f"Anomalous/late capture parked in refund clearing ({reason}) for {order.order_number}",
        entries=[
            {
                "account": cash_acc,
                "entry_side": LedgerEntrySide.DEBIT,
                "amount": _q2(captured_amount),
                "order_id": order.id,
                "payment_attempt_id": payment_attempt_id,
            },
            {
                "account": refund_clear_acc,
                "entry_side": LedgerEntrySide.CREDIT,
                "amount": _q2(captured_amount),
                "order_id": order.id,
                "payment_attempt_id": payment_attempt_id,
            },
        ],
        created_by_user_id=actor_user_id,
    )


def post_refund_reversal_under_locks(
    db: Session,
    *,
    locked_order: Order,
    locked_refund: PaymentRefund,
    actor_user_id: uuid.UUID | None = None,
) -> LedgerTransaction:
    """Post idempotent balanced ledger reversal when a refund completes."""
    currency = locked_refund.currency.upper()
    refund_amt = _q2(locked_refund.amount)
    cash_acc = get_platform_account(
        db, account_type=LedgerAccountType.ASSET_CASH_CLEARING, currency=currency
    )

    # Check if an anomaly capture parked this attempt in refund clearing (do NOT touch supplier payable)
    anomaly_tx = db.scalar(
        select(LedgerTransaction).where(
            LedgerTransaction.idempotency_key
            == f"ledger:capture_anomaly:{locked_refund.payment_attempt_id}"
        )
    )
    normal_capture_tx = db.scalar(
        select(LedgerTransaction).where(
            LedgerTransaction.idempotency_key
            == f"ledger:capture:{locked_refund.payment_attempt_id}"
        )
    )

    if anomaly_tx is not None or normal_capture_tx is None:
        refund_clear_acc = get_platform_account(
            db, account_type=LedgerAccountType.CONTRA_REFUND_CLEARING, currency=currency
        )
        return post_balanced_ledger_transaction(
            db,
            transaction_type=LedgerTransactionType.REFUND_REVERSAL,
            reference_type="payment_refund",
            reference_id=locked_refund.id,
            idempotency_key=f"ledger:refund:{locked_refund.id}",
            currency=currency,
            description=f"Refund reversal from clearing for order {locked_order.order_number}",
            reversal_of_transaction_id=anomaly_tx.id if anomaly_tx else None,
            entries=[
                {
                    "account": refund_clear_acc,
                    "entry_side": LedgerEntrySide.DEBIT,
                    "amount": refund_amt,
                    "order_id": locked_order.id,
                    "payment_attempt_id": locked_refund.payment_attempt_id,
                    "payment_refund_id": locked_refund.id,
                },
                {
                    "account": cash_acc,
                    "entry_side": LedgerEntrySide.CREDIT,
                    "amount": refund_amt,
                    "order_id": locked_order.id,
                    "payment_attempt_id": locked_refund.payment_attempt_id,
                    "payment_refund_id": locked_refund.id,
                },
            ],
            created_by_user_id=actor_user_id,
        )

    # Normal captured order refund -> reverse supplier payable & platform commission proportionally
    comm_acc = get_platform_account(
        db, account_type=LedgerAccountType.REVENUE_PLATFORM_COMMISSION, currency=currency
    )
    subs = list(
        db.scalars(
            select(SupplierOrder)
            .where(SupplierOrder.order_id == locked_order.id)
            .order_by(SupplierOrder.id.asc())
        ).all()
    )
    order_total = locked_order.total_amount if locked_order.total_amount > _ZERO else refund_amt
    prior_refunded = _q2(
        Decimal(
            db.scalar(
                select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
                    LedgerEntry.order_id == locked_order.id,
                    LedgerEntry.ledger_account_id == cash_acc.id,
                    LedgerEntry.entry_side == LedgerEntrySide.CREDIT,
                    LedgerEntry.payment_refund_id.is_not(None),
                    LedgerEntry.payment_refund_id != locked_refund.id,
                )
            )
            or 0
        )
    )
    is_final_full_refund = (prior_refunded + refund_amt) >= order_total
    ratio = min(Decimal("1"), refund_amt / order_total)

    lines: list[dict] = []
    debited_total = _ZERO
    for idx, sub in enumerate(subs):
        is_last = idx == len(subs) - 1
        sup_acc = get_supplier_payable_account(
            db, supplier_profile_id=sub.supplier_profile_id, currency=currency
        )
        already_rev_comm = _q2(
            Decimal(
                db.scalar(
                    select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
                        LedgerEntry.ledger_account_id == comm_acc.id,
                        LedgerEntry.supplier_order_id == sub.id,
                        LedgerEntry.entry_side == LedgerEntrySide.DEBIT,
                        LedgerEntry.payment_refund_id.is_not(None),
                    )
                )
                or 0
            )
        )
        already_rev_net = _q2(
            Decimal(
                db.scalar(
                    select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
                        LedgerEntry.ledger_account_id == sup_acc.id,
                        LedgerEntry.supplier_order_id == sub.id,
                        LedgerEntry.entry_side == LedgerEntrySide.DEBIT,
                        LedgerEntry.payment_refund_id.is_not(None),
                    )
                )
                or 0
            )
        )
        rem_sub_comm = max(_ZERO, sub.commission_amount - already_rev_comm)
        rem_sub_net = max(_ZERO, sub.supplier_net_amount - already_rev_net)
        rem_sub_total = rem_sub_comm + rem_sub_net

        if is_final_full_refund:
            rev_comm = min(rem_sub_comm, refund_amt - debited_total)
            rev_net = min(rem_sub_net, max(_ZERO, (refund_amt - debited_total) - rev_comm))
            sub_refund = rev_comm + rev_net
        else:
            if is_last:
                sub_refund = min(rem_sub_total, max(_ZERO, refund_amt - debited_total))
            else:
                sub_refund = min(rem_sub_total, _q2(sub.gross_amount * ratio))
            if sub_refund <= _ZERO:
                continue
            rev_comm = min(
                rem_sub_comm,
                min(sub_refund, _q2(sub_refund * sub.commission_rate)),
            )
            rev_net = min(rem_sub_net, sub_refund - rev_comm)
            # If net hits cap because of earlier rounding, absorb remaining slice in commission up to cap
            if (rev_comm + rev_net) < sub_refund and rem_sub_comm > rev_comm:
                extra_comm = min(rem_sub_comm - rev_comm, sub_refund - (rev_comm + rev_net))
                rev_comm += extra_comm

        if rev_comm > _ZERO:
            lines.append(
                {
                    "account": comm_acc,
                    "entry_side": LedgerEntrySide.DEBIT,
                    "amount": rev_comm,
                    "order_id": locked_order.id,
                    "supplier_order_id": sub.id,
                    "supplier_profile_id": sub.supplier_profile_id,
                    "payment_attempt_id": locked_refund.payment_attempt_id,
                    "payment_refund_id": locked_refund.id,
                }
            )
        if rev_net > _ZERO:
            lines.append(
                {
                    "account": sup_acc,
                    "entry_side": LedgerEntrySide.DEBIT,
                    "amount": rev_net,
                    "order_id": locked_order.id,
                    "supplier_order_id": sub.id,
                    "supplier_profile_id": sub.supplier_profile_id,
                    "payment_attempt_id": locked_refund.payment_attempt_id,
                    "payment_refund_id": locked_refund.id,
                }
            )
        debited_total += (rev_comm + rev_net)

    if debited_total < refund_amt:
        refund_clear_acc = get_platform_account(
            db, account_type=LedgerAccountType.CONTRA_REFUND_CLEARING, currency=currency
        )
        lines.append(
            {
                "account": refund_clear_acc,
                "entry_side": LedgerEntrySide.DEBIT,
                "amount": refund_amt - debited_total,
                "order_id": locked_order.id,
                "payment_attempt_id": locked_refund.payment_attempt_id,
                "payment_refund_id": locked_refund.id,
            }
        )

    lines.append(
        {
            "account": cash_acc,
            "entry_side": LedgerEntrySide.CREDIT,
            "amount": refund_amt,
            "order_id": locked_order.id,
            "payment_attempt_id": locked_refund.payment_attempt_id,
            "payment_refund_id": locked_refund.id,
        }
    )

    return post_balanced_ledger_transaction(
        db,
        transaction_type=LedgerTransactionType.REFUND_REVERSAL,
        reference_type="payment_refund",
        reference_id=locked_refund.id,
        idempotency_key=f"ledger:refund:{locked_refund.id}",
        currency=currency,
        description=f"Refund & commission reversal for order {locked_order.order_number}",
        reversal_of_transaction_id=normal_capture_tx.id,
        entries=lines,
        created_by_user_id=actor_user_id,
    )


def upsert_commission_config(
    db: Session,
    *,
    admin_user: User,
    payload: CommissionConfigUpsertRequest,
    ip_address: str | None = None,
) -> CommissionConfigOut:
    """Create a new active platform-default or supplier commission rate while preserving history."""
    sup_profile: SupplierProfile | None = None
    if payload.scope == CommissionScope.PLATFORM_DEFAULT:
        if payload.supplier_profile_id is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="supplier_profile_id must be null for platform_default commission scope.",
            )
        existing_active = db.scalars(
            select(CommissionConfig)
            .where(
                CommissionConfig.scope == CommissionScope.PLATFORM_DEFAULT,
                CommissionConfig.is_active.is_(True),
            )
            .with_for_update()
        ).all()
    else:
        if payload.supplier_profile_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="supplier_profile_id is required for supplier_override scope.",
            )
        sup_profile = db.get(SupplierProfile, payload.supplier_profile_id)
        if sup_profile is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Supplier profile not found.",
            )
        existing_active = db.scalars(
            select(CommissionConfig)
            .where(
                CommissionConfig.scope == CommissionScope.SUPPLIER_OVERRIDE,
                CommissionConfig.supplier_profile_id == sup_profile.id,
                CommissionConfig.is_active.is_(True),
            )
            .with_for_update()
        ).all()

    for old in existing_active:
        old.is_active = False
    db.flush()

    new_cfg = CommissionConfig(
        id=uuid.uuid4(),
        scope=payload.scope,
        supplier_profile_id=payload.supplier_profile_id,
        commission_rate=payload.commission_rate.quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        ),
        is_active=True,
        effective_from=datetime.now(UTC),
        notes=payload.notes,
        created_by_user_id=admin_user.id,
    )
    db.add(new_cfg)
    record_audit_event(
        db,
        actor_user_id=admin_user.id,
        action="commission_config_updated",
        entity_type="commission_config",
        entity_id=new_cfg.id,
        details={
            "scope": new_cfg.scope.value,
            "supplier_profile_id": (
                str(new_cfg.supplier_profile_id)
                if new_cfg.supplier_profile_id
                else None
            ),
            "commission_rate": str(new_cfg.commission_rate),
        },
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(new_cfg)
    return CommissionConfigOut(
        id=new_cfg.id,
        scope=new_cfg.scope,
        supplier_profile_id=new_cfg.supplier_profile_id,
        supplier_display_name=sup_profile.display_name if sup_profile else None,
        commission_rate=new_cfg.commission_rate,
        is_active=new_cfg.is_active,
        effective_from=new_cfg.effective_from,
        notes=new_cfg.notes,
        created_by_user_id=new_cfg.created_by_user_id,
        created_at=new_cfg.created_at,
    )


def list_commission_configs(
    db: Session, *, active_only: bool = True
) -> list[CommissionConfigOut]:
    stmt = select(CommissionConfig).order_by(
        CommissionConfig.scope.asc(), CommissionConfig.effective_from.desc()
    )
    if active_only:
        stmt = stmt.where(CommissionConfig.is_active.is_(True))
    configs = list(db.scalars(stmt).all())
    sup_ids = {c.supplier_profile_id for c in configs if c.supplier_profile_id}
    sup_map = (
        {
            sp.id: sp.display_name
            for sp in db.scalars(
                select(SupplierProfile).where(SupplierProfile.id.in_(sup_ids))
            ).all()
        }
        if sup_ids
        else {}
    )
    return [
        CommissionConfigOut(
            id=c.id,
            scope=c.scope,
            supplier_profile_id=c.supplier_profile_id,
            supplier_display_name=(
                sup_map.get(c.supplier_profile_id)
                if c.supplier_profile_id
                else None
            ),
            commission_rate=c.commission_rate,
            is_active=c.is_active,
            effective_from=c.effective_from,
            notes=c.notes,
            created_by_user_id=c.created_by_user_id,
            created_at=c.created_at,
        )
        for c in configs
    ]


def list_commission_report(
    db: Session,
    *,
    supplier_profile_id: uuid.UUID | None = None,
    limit: int = 100,
) -> list[CommissionReportRowOut]:
    stmt = (
        select(SupplierOrder, Order, SupplierProfile)
        .join(Order, Order.id == SupplierOrder.order_id)
        .join(
            SupplierProfile,
            SupplierProfile.id == SupplierOrder.supplier_profile_id,
        )
        .order_by(SupplierOrder.created_at.desc())
        .limit(limit)
    )
    if supplier_profile_id is not None:
        stmt = stmt.where(SupplierOrder.supplier_profile_id == supplier_profile_id)
    rows = db.execute(stmt).all()
    return [
        CommissionReportRowOut(
            supplier_order_id=so.id,
            sub_order_number=so.sub_order_number,
            order_id=ord_row.id,
            order_number=ord_row.order_number,
            supplier_profile_id=sp.id,
            supplier_display_name=sp.display_name,
            currency=so.currency,
            gross_amount=so.gross_amount,
            commission_rate=so.commission_rate,
            commission_amount=so.commission_amount,
            supplier_net_amount=so.supplier_net_amount,
            payment_status=ord_row.payment_status.value,
            fulfilment_status=so.fulfilment_status.value,
            created_at=so.created_at,
        )
        for so, ord_row, sp in rows
    ]


def get_financial_reconciliation_report(
    db: Session, *, currency: str = "INR"
) -> FinancialReconciliationReportOut:
    """Compute trial balance across all double-entry ledger accounts and business totals."""
    norm_currency = currency.strip().upper()
    accounts = list(
        db.scalars(
            select(LedgerAccount)
            .where(LedgerAccount.currency == norm_currency)
            .order_by(LedgerAccount.account_type.asc(), LedgerAccount.code.asc())
        ).all()
    )
    sums_by_acc = {
        row[0]: (_q2(Decimal(row[1] or 0)), _q2(Decimal(row[2] or 0)))
        for row in db.execute(
            select(
                LedgerEntry.ledger_account_id,
                func.coalesce(
                    func.sum(
                        case(
                            (
                                LedgerEntry.entry_side == LedgerEntrySide.DEBIT,
                                LedgerEntry.amount,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                LedgerEntry.entry_side == LedgerEntrySide.CREDIT,
                                LedgerEntry.amount,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ),
            )
            .where(LedgerEntry.currency == norm_currency)
            .group_by(LedgerEntry.ledger_account_id)
        ).all()
    }

    total_debits = _ZERO
    total_credits = _ZERO
    commission_recognized = _ZERO
    supplier_payable_remaining = _ZERO
    account_outs: list[LedgerAccountBalanceOut] = []

    for acc in accounts:
        dr, cr = sums_by_acc.get(acc.id, (_ZERO, _ZERO))
        total_debits += dr
        total_credits += cr
        if acc.account_type in {
            LedgerAccountType.ASSET_CASH_CLEARING,
            LedgerAccountType.CONTRA_REFUND_CLEARING,
        }:
            net_bal = dr - cr
        else:
            net_bal = cr - dr

        if acc.account_type == LedgerAccountType.REVENUE_PLATFORM_COMMISSION:
            commission_recognized += net_bal
        elif acc.account_type == LedgerAccountType.LIABILITY_SUPPLIER_PAYABLE:
            supplier_payable_remaining += net_bal

        account_outs.append(
            LedgerAccountBalanceOut(
                account_id=acc.id,
                code=acc.code,
                name=acc.name,
                account_type=acc.account_type,
                supplier_profile_id=acc.supplier_profile_id,
                currency=acc.currency,
                total_debits=dr,
                total_credits=cr,
                net_balance=net_bal,
            )
        )

    captured_orders = _q2(
        Decimal(
            db.scalar(
                select(func.coalesce(func.sum(Order.total_amount), 0)).where(
                    Order.currency == norm_currency,
                    Order.payment_status == OrderPaymentStatus.CAPTURED,
                )
            )
            or 0
        )
    )
    refunds_succeeded = _q2(
        Decimal(
            db.scalar(
                select(func.coalesce(func.sum(PaymentRefund.amount), 0)).where(
                    PaymentRefund.currency == norm_currency,
                    PaymentRefund.status == PaymentRefundStatus.SUCCEEDED,
                )
            )
            or 0
        )
    )
    settled_payouts = _q2(
        Decimal(
            db.scalar(
                select(func.coalesce(func.sum(SettlementBatch.total_net_amount), 0)).where(
                    SettlementBatch.currency == norm_currency,
                    SettlementBatch.status == SettlementStatus.SETTLED,
                )
            )
            or 0
        )
    )
    pending_settlements = _q2(
        Decimal(
            db.scalar(
                select(func.coalesce(func.sum(SettlementBatch.total_net_amount), 0)).where(
                    SettlementBatch.currency == norm_currency,
                    SettlementBatch.status.in_(
                        [
                            SettlementStatus.PENDING_APPROVAL,
                            SettlementStatus.APPROVED,
                            SettlementStatus.PROCESSING,
                        ]
                    ),
                )
            )
            or 0
        )
    )

    return FinancialReconciliationReportOut(
        currency=norm_currency,
        is_balanced=(total_debits == total_credits),
        total_ledger_debits=total_debits,
        total_ledger_credits=total_credits,
        total_captured_orders=captured_orders,
        total_refunds_succeeded=refunds_succeeded,
        total_commission_recognized=commission_recognized,
        total_supplier_payable_remaining=supplier_payable_remaining,
        total_settled_payouts=settled_payouts,
        total_pending_settlements=pending_settlements,
        accounts=account_outs,
    )


def list_ledger_transactions(
    db: Session,
    *,
    transaction_type: LedgerTransactionType | None = None,
    order_id: uuid.UUID | None = None,
    supplier_profile_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> LedgerTransactionListResponse:
    filters = []
    if transaction_type is not None:
        filters.append(LedgerTransaction.transaction_type == transaction_type)
    if order_id is not None:
        filters.append(
            LedgerTransaction.id.in_(
                select(LedgerEntry.ledger_transaction_id).where(
                    LedgerEntry.order_id == order_id
                )
            )
        )
    if supplier_profile_id is not None:
        filters.append(
            LedgerTransaction.id.in_(
                select(LedgerEntry.ledger_transaction_id).where(
                    LedgerEntry.supplier_profile_id == supplier_profile_id
                )
            )
        )

    total = int(
        db.scalar(select(func.count(LedgerTransaction.id)).where(*filters)) or 0
    )
    total_pages = max(1, math.ceil(total / page_size))

    txs = list(
        db.scalars(
            select(LedgerTransaction)
            .options(selectinload(LedgerTransaction.entries))
            .where(*filters)
            .order_by(LedgerTransaction.posted_at.desc(), LedgerTransaction.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    acc_ids = {e.ledger_account_id for tx in txs for e in tx.entries}
    acc_map = (
        {
            a.id: a
            for a in db.scalars(
                select(LedgerAccount).where(LedgerAccount.id.in_(acc_ids))
            ).all()
        }
        if acc_ids
        else {}
    )

    items: list[LedgerTransactionOut] = []
    for tx in txs:
        tot_dr = _ZERO
        tot_cr = _ZERO
        entry_outs: list[LedgerEntryOut] = []
        for e in tx.entries:
            acc = acc_map[e.ledger_account_id]
            if e.entry_side == LedgerEntrySide.DEBIT:
                tot_dr += e.amount
            else:
                tot_cr += e.amount
            entry_outs.append(
                LedgerEntryOut(
                    id=e.id,
                    ledger_transaction_id=e.ledger_transaction_id,
                    ledger_account_id=e.ledger_account_id,
                    account_code=acc.code,
                    account_type=acc.account_type,
                    entry_side=e.entry_side,
                    amount=e.amount,
                    currency=e.currency,
                    order_id=e.order_id,
                    supplier_order_id=e.supplier_order_id,
                    supplier_profile_id=e.supplier_profile_id,
                    payment_attempt_id=e.payment_attempt_id,
                    payment_refund_id=e.payment_refund_id,
                    settlement_batch_id=e.settlement_batch_id,
                    created_at=e.created_at,
                )
            )
        items.append(
            LedgerTransactionOut(
                id=tx.id,
                transaction_type=tx.transaction_type,
                reference_type=tx.reference_type,
                reference_id=tx.reference_id,
                idempotency_key=tx.idempotency_key,
                currency=tx.currency,
                description=tx.description,
                reversal_of_transaction_id=tx.reversal_of_transaction_id,
                posted_at=tx.posted_at,
                created_at=tx.created_at,
                total_debits=tot_dr,
                total_credits=tot_cr,
                entries=entry_outs,
            )
        )

    return LedgerTransactionListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def _compute_supplier_order_settlement_eligibility(
    db: Session,
    *,
    supplier_order: SupplierOrder,
    parent_order: Order,
    exclude_batch_id: uuid.UUID | None = None,
) -> tuple[bool, Decimal, Decimal, Decimal]:
    """Return (is_eligible, already_allocated_or_settled, reversed_amount, eligible_remaining)."""
    sup_acc = db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.account_type == LedgerAccountType.LIABILITY_SUPPLIER_PAYABLE,
            LedgerAccount.supplier_profile_id == supplier_order.supplier_profile_id,
            LedgerAccount.currency == supplier_order.currency,
        )
    )
    if sup_acc is None:
        return False, _ZERO, _ZERO, _ZERO

    # Sum ledger credits (recognized payable) & debits (refund reversals + settled payouts)
    credited = _q2(
        Decimal(
            db.scalar(
                select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
                    LedgerEntry.ledger_account_id == sup_acc.id,
                    LedgerEntry.supplier_order_id == supplier_order.id,
                    LedgerEntry.entry_side == LedgerEntrySide.CREDIT,
                )
            )
            or 0
        )
    )
    reversed_amt = _q2(
        Decimal(
            db.scalar(
                select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
                    LedgerEntry.ledger_account_id == sup_acc.id,
                    LedgerEntry.supplier_order_id == supplier_order.id,
                    LedgerEntry.entry_side == LedgerEntrySide.DEBIT,
                    LedgerEntry.payment_refund_id.is_not(None),
                )
            )
            or 0
        )
    )
    alloc_filters = [
        SettlementLineItem.supplier_order_id == supplier_order.id,
        SettlementBatch.status.in_(
            [
                SettlementStatus.PENDING_APPROVAL,
                SettlementStatus.APPROVED,
                SettlementStatus.PROCESSING,
                SettlementStatus.SETTLED,
            ]
        ),
    ]
    if exclude_batch_id is not None:
        alloc_filters.append(SettlementBatch.id != exclude_batch_id)

    allocated_or_settled = _q2(
        Decimal(
            db.scalar(
                select(func.coalesce(func.sum(SettlementLineItem.settled_amount), 0))
                .join(
                    SettlementBatch,
                    SettlementBatch.id == SettlementLineItem.settlement_batch_id,
                )
                .where(*alloc_filters)
            )
            or 0
        )
    )

    eligible_status = (
        parent_order.payment_status == OrderPaymentStatus.CAPTURED
        and parent_order.order_status
        not in {OrderStatus.CANCELLED, OrderStatus.REQUIRES_REFUND}
        and supplier_order.fulfilment_status
        in {
            SupplierFulfilmentStatus.DELIVERED,
            SupplierFulfilmentStatus.COMPLETED,
        }
    )
    remaining = max(_ZERO, credited - reversed_amt - allocated_or_settled)
    return eligible_status and remaining > _ZERO, allocated_or_settled, reversed_amt, remaining


def get_supplier_earnings_summary(
    db: Session,
    *,
    supplier_profile: SupplierProfile,
    settings: Settings,
    currency: str = "INR",
) -> SupplierEarningsSummaryOut:
    """Compute real ledger-backed earnings, commissions, and settleable payable balance for one supplier."""
    norm_currency = currency.strip().upper()
    active_rate = resolve_commission_rate_for_supplier(
        db, supplier_profile_id=supplier_profile.id, settings=settings
    )
    sub_orders = db.execute(
        select(SupplierOrder, Order)
        .join(Order, Order.id == SupplierOrder.order_id)
        .where(
            SupplierOrder.supplier_profile_id == supplier_profile.id,
            SupplierOrder.currency == norm_currency,
            Order.payment_status == OrderPaymentStatus.CAPTURED,
        )
        .order_by(SupplierOrder.created_at.desc())
    ).all()

    total_gross = _ZERO
    total_comm = _ZERO
    total_net = _ZERO
    for so, _ord in sub_orders:
        total_gross += so.gross_amount
        total_comm += so.commission_amount
        total_net += so.supplier_net_amount

    sup_acc = db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.account_type == LedgerAccountType.LIABILITY_SUPPLIER_PAYABLE,
            LedgerAccount.supplier_profile_id == supplier_profile.id,
            LedgerAccount.currency == norm_currency,
        )
    )
    refund_reversed = _ZERO
    settled_payouts = _ZERO
    available_payable = _ZERO
    if sup_acc is not None:
        credits = _q2(
            Decimal(
                db.scalar(
                    select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
                        LedgerEntry.ledger_account_id == sup_acc.id,
                        LedgerEntry.entry_side == LedgerEntrySide.CREDIT,
                    )
                )
                or 0
            )
        )
        debits = _q2(
            Decimal(
                db.scalar(
                    select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
                        LedgerEntry.ledger_account_id == sup_acc.id,
                        LedgerEntry.entry_side == LedgerEntrySide.DEBIT,
                    )
                )
                or 0
            )
        )
        refund_reversed = _q2(
            Decimal(
                db.scalar(
                    select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
                        LedgerEntry.ledger_account_id == sup_acc.id,
                        LedgerEntry.entry_side == LedgerEntrySide.DEBIT,
                        LedgerEntry.payment_refund_id.is_not(None),
                    )
                )
                or 0
            )
        )
        settled_payouts = _q2(
            Decimal(
                db.scalar(
                    select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
                        LedgerEntry.ledger_account_id == sup_acc.id,
                        LedgerEntry.entry_side == LedgerEntrySide.DEBIT,
                        LedgerEntry.settlement_batch_id.is_not(None),
                    )
                )
                or 0
            )
        )
        available_payable = credits - debits

    pending_settlement = _q2(
        Decimal(
            db.scalar(
                select(func.coalesce(func.sum(SettlementBatch.total_net_amount), 0)).where(
                    SettlementBatch.supplier_profile_id == supplier_profile.id,
                    SettlementBatch.currency == norm_currency,
                    SettlementBatch.status.in_(
                        [
                            SettlementStatus.PENDING_APPROVAL,
                            SettlementStatus.APPROVED,
                            SettlementStatus.PROCESSING,
                        ]
                    ),
                )
            )
            or 0
        )
    )

    eligible_orders: list[EligibleSupplierOrderOut] = []
    eligible_total = _ZERO
    for so, ord_row in sub_orders:
        is_elig, alloc, rev_amt, rem = _compute_supplier_order_settlement_eligibility(
            db, supplier_order=so, parent_order=ord_row
        )
        if is_elig:
            eligible_total += rem
            eligible_orders.append(
                EligibleSupplierOrderOut(
                    supplier_order_id=so.id,
                    sub_order_number=so.sub_order_number,
                    order_id=ord_row.id,
                    order_number=ord_row.order_number,
                    currency=so.currency,
                    gross_amount=so.gross_amount,
                    commission_amount=so.commission_amount,
                    supplier_net_amount=so.supplier_net_amount,
                    already_allocated_or_settled=alloc,
                    reversed_amount=rev_amt,
                    eligible_remaining=rem,
                    delivered_at=so.delivered_at,
                )
            )

    return SupplierEarningsSummaryOut(
        supplier_profile_id=supplier_profile.id,
        supplier_display_name=supplier_profile.display_name,
        currency=norm_currency,
        active_commission_rate=active_rate,
        total_gross_captured=total_gross,
        total_commission_deducted=total_comm,
        total_net_earned=total_net,
        total_refund_reversed=refund_reversed,
        total_settled_payouts=settled_payouts,
        pending_settlement_amount=pending_settlement,
        available_payable_balance=available_payable,
        eligible_for_settlement_amount=eligible_total,
        eligible_orders=eligible_orders,
    )


def _to_settlement_batch_out(
    db: Session, *, batch: SettlementBatch
) -> SettlementBatchOut:
    sp = db.get(SupplierProfile, batch.supplier_profile_id)
    sub_ids = {li.supplier_order_id for li in batch.line_items}
    sub_num_map = (
        {
            so.id: so.sub_order_number
            for so in db.scalars(
                select(SupplierOrder).where(SupplierOrder.id.in_(sub_ids))
            ).all()
        }
        if sub_ids
        else {}
    )
    return SettlementBatchOut(
        id=batch.id,
        batch_number=batch.batch_number,
        supplier_profile_id=batch.supplier_profile_id,
        supplier_display_name=sp.display_name if sp else None,
        currency=batch.currency,
        total_gross_amount=batch.total_gross_amount,
        total_commission_amount=batch.total_commission_amount,
        total_net_amount=batch.total_net_amount,
        status=batch.status,
        payout_method=batch.payout_method,
        payout_reference=batch.payout_reference,
        failure_reason=batch.failure_reason,
        notes=batch.notes,
        approved_by_user_id=batch.approved_by_user_id,
        approved_at=batch.approved_at,
        processed_at=batch.processed_at,
        failed_at=batch.failed_at,
        cancelled_at=batch.cancelled_at,
        ledger_transaction_id=batch.ledger_transaction_id,
        created_at=batch.created_at,
        updated_at=batch.updated_at,
        line_items=[
            SettlementLineItemOut(
                id=li.id,
                supplier_order_id=li.supplier_order_id,
                sub_order_number=sub_num_map.get(li.supplier_order_id),
                order_id=li.order_id,
                currency=li.currency,
                supplier_order_net_amount=li.supplier_order_net_amount,
                settled_amount=li.settled_amount,
                created_at=li.created_at,
            )
            for li in batch.line_items
        ],
    )


def create_settlement_batch(
    db: Session,
    *,
    admin_user: User,
    payload: SettlementBatchCreateRequest,
    raw_idempotency_key: str,
    ip_address: str | None = None,
) -> tuple[SettlementBatchOut, bool]:
    """Create a settlement batch with canonical Order -> SupplierOrder -> SupplierProfile locking."""
    idempotency_key = _validate_idempotency_key(raw_idempotency_key)
    req_sub_ids = [alloc.supplier_order_id for alloc in payload.allocations]
    if len(set(req_sub_ids)) != len(req_sub_ids):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Duplicate supplier_order_id entries in settlement allocations are not allowed.",
        )

    # Read parent Order IDs first (unlocked) so canonical lock ordering stays Order -> SupplierOrder -> SupplierProfile
    discovered_parent_ids = sorted(
        {
            row
            for row in db.scalars(
                select(SupplierOrder.order_id).where(
                    SupplierOrder.id.in_(sorted(req_sub_ids))
                )
            ).all()
        }
    )
    order_map = (
        {
            o.id: o
            for o in db.scalars(
                select(Order)
                .where(Order.id.in_(discovered_parent_ids))
                .order_by(Order.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            ).all()
        }
        if discovered_parent_ids
        else {}
    )
    locked_subs = list(
        db.scalars(
            select(SupplierOrder)
            .where(SupplierOrder.id.in_(sorted(req_sub_ids)))
            .order_by(SupplierOrder.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )
    if len(locked_subs) != len(req_sub_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more supplier sub-orders were not found.",
        )
    sub_map = {so.id: so for so in locked_subs}

    sup_profile = db.scalar(
        select(SupplierProfile)
        .where(SupplierProfile.id == payload.supplier_profile_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if sup_profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Supplier profile not found."
        )

    existing = db.scalar(
        select(SettlementBatch)
        .options(selectinload(SettlementBatch.line_items))
        .where(SettlementBatch.idempotency_key == idempotency_key)
    )
    if existing is not None:
        req_fingerprint = sorted(
            (alloc.supplier_order_id, _q2(alloc.amount) if alloc.amount is not None else None)
            for alloc in payload.allocations
        )
        existing_sig_strict = sorted(
            (li.supplier_order_id, _q2(li.settled_amount))
            for li in existing.line_items
        )
        existing_ids_only = sorted(li.supplier_order_id for li in existing.line_items)
        req_ids_only = sorted(a[0] for a in req_fingerprint)
        amounts_match = all(
            (req_amt is None or req_amt == existing_amt)
            for (_, req_amt), (_, existing_amt) in zip(req_fingerprint, existing_sig_strict)
        )
        if (
            existing.supplier_profile_id != sup_profile.id
            or existing.currency != payload.currency
            or req_ids_only != existing_ids_only
            or not amounts_match
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key was already used for different supplier, currency, or settlement allocations.",
            )
        return _to_settlement_batch_out(db, batch=existing), False

    total_gross = _ZERO
    total_comm = _ZERO
    total_net = _ZERO
    line_items_to_create: list[SettlementLineItem] = []

    for alloc in payload.allocations:
        so = sub_map[alloc.supplier_order_id]
        ord_row = order_map.get(so.order_id) or db.scalar(
            select(Order)
            .where(Order.id == so.order_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if so.supplier_profile_id != sup_profile.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Supplier sub-order does not belong to target supplier.",
            )
        if so.currency != payload.currency:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Settlement currency mismatch.",
            )
        is_elig, _alloc, _rev, rem = _compute_supplier_order_settlement_eligibility(
            db, supplier_order=so, parent_order=ord_row
        )
        if not is_elig:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Sub-order {so.sub_order_number} is not eligible for settlement.",
            )
        amt = _q2(alloc.amount) if alloc.amount is not None else rem
        if amt <= _ZERO or amt > rem:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Requested amount ({amt}) exceeds remaining eligible payable ({rem}) for {so.sub_order_number}.",
            )

        # Compute commission share without cumulative rounding drift across partial settlements
        prior_allocs = list(
            db.execute(
                select(
                    SettlementLineItem.settled_amount,
                    SettlementBatch.total_commission_amount,
                    SettlementBatch.total_net_amount,
                )
                .join(
                    SettlementBatch,
                    SettlementBatch.id == SettlementLineItem.settlement_batch_id,
                )
                .where(
                    SettlementLineItem.supplier_order_id == so.id,
                    SettlementBatch.status.in_(
                        [
                            SettlementStatus.PENDING_APPROVAL,
                            SettlementStatus.APPROVED,
                            SettlementStatus.PROCESSING,
                            SettlementStatus.SETTLED,
                        ]
                    ),
                )
            ).all()
        )
        prior_comm_est = sum(
            (
                _q2(so.commission_amount * (Decimal(s_amt) / so.supplier_net_amount))
                if so.supplier_net_amount > _ZERO
                else _ZERO
                for s_amt, _, _ in prior_allocs
            ),
            _ZERO,
        )
        if amt == rem:
            prop_comm = max(_ZERO, so.commission_amount - prior_comm_est)
        else:
            ratio = (
                amt / so.supplier_net_amount
                if so.supplier_net_amount > _ZERO
                else Decimal("1")
            )
            prop_comm = min(
                max(_ZERO, so.commission_amount - prior_comm_est),
                _q2(so.commission_amount * ratio),
            )
        prop_gross = amt + prop_comm
        total_net += amt
        total_comm += prop_comm
        total_gross += prop_gross
        line_items_to_create.append(
            SettlementLineItem(
                id=uuid.uuid4(),
                settlement_batch_id=uuid.uuid4(),  # set to batch.id below
                supplier_order_id=so.id,
                order_id=ord_row.id,
                currency=payload.currency,
                supplier_order_net_amount=so.supplier_net_amount,
                settled_amount=amt,
            )
        )

    batch = SettlementBatch(
        id=uuid.uuid4(),
        batch_number=_generate_batch_number(),
        supplier_profile_id=sup_profile.id,
        currency=payload.currency,
        total_gross_amount=total_gross,
        total_commission_amount=total_comm,
        total_net_amount=total_net,
        status=SettlementStatus.PENDING_APPROVAL,
        idempotency_key=idempotency_key,
        payout_method=payload.payout_method,
        notes=payload.notes,
        created_by_user_id=admin_user.id,
    )
    db.add(batch)
    db.flush()
    for li in line_items_to_create:
        li.settlement_batch_id = batch.id
        db.add(li)

    record_audit_event(
        db,
        actor_user_id=admin_user.id,
        action="settlement_batch_created",
        entity_type="settlement_batch",
        entity_id=batch.id,
        details={
            "batch_number": batch.batch_number,
            "supplier_profile_id": str(sup_profile.id),
            "total_net_amount": str(batch.total_net_amount),
            "line_count": len(line_items_to_create),
        },
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(batch)
    return _to_settlement_batch_out(db, batch=batch), True


def approve_settlement_batch(
    db: Session,
    *,
    batch_id: uuid.UUID,
    admin_user: User,
    ip_address: str | None = None,
) -> SettlementBatchOut:
    batch = db.scalar(
        select(SettlementBatch)
        .options(selectinload(SettlementBatch.line_items))
        .where(SettlementBatch.id == batch_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if batch is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Settlement batch not found."
        )
    if batch.status == SettlementStatus.APPROVED:
        db.commit()
        return _to_settlement_batch_out(db, batch=batch)
    if batch.status != SettlementStatus.PENDING_APPROVAL:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot approve settlement batch in status '{batch.status.value}'.",
        )

    batch.status = SettlementStatus.APPROVED
    batch.approved_by_user_id = admin_user.id
    batch.approved_at = datetime.now(UTC)
    record_audit_event(
        db,
        actor_user_id=admin_user.id,
        action="settlement_batch_approved",
        entity_type="settlement_batch",
        entity_id=batch.id,
        details={"batch_number": batch.batch_number},
        ip_address=ip_address,
    )
    db.commit()
    notification_service.notify_supplier_team(
        db,
        supplier_profile_id=batch.supplier_profile_id,
        event_type="settlement_status_changed",
        title=f"Settlement Batch {batch.batch_number} Approved",
        message=f"Settlement batch {batch.batch_number} ({batch.total_net_amount} {batch.currency}) has been approved.",
        idempotency_key_prefix=f"settle_appr:{batch.id}",
        settings=get_settings(),
        entity_type="settlement_batch",
        entity_id=batch.id,
        action_url="/supplier/settlements",
    )
    db.commit()
    return _to_settlement_batch_out(db, batch=batch)


def process_settlement_batch(
    db: Session,
    *,
    batch_id: uuid.UUID,
    admin_user: User,
    payload: SettlementProcessRequest,
    ip_address: str | None = None,
) -> SettlementBatchOut:
    """Execute or retry an approved settlement batch with canonical locks and per-sub-order revalidation."""
    batch_pre = db.scalar(
        select(SettlementBatch)
        .options(selectinload(SettlementBatch.line_items))
        .where(SettlementBatch.id == batch_id)
    )
    if batch_pre is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Settlement batch not found."
        )

    # Canonical Lock Order: Order -> SupplierOrder -> SupplierProfile -> SettlementBatch
    parent_ids = sorted({li.order_id for li in batch_pre.line_items})
    sub_ids = sorted({li.supplier_order_id for li in batch_pre.line_items})
    order_map = (
        {
            o.id: o
            for o in db.scalars(
                select(Order)
                .where(Order.id.in_(parent_ids))
                .order_by(Order.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            ).all()
        }
        if parent_ids
        else {}
    )
    sub_map = (
        {
            s.id: s
            for s in db.scalars(
                select(SupplierOrder)
                .where(SupplierOrder.id.in_(sub_ids))
                .order_by(SupplierOrder.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            ).all()
        }
        if sub_ids
        else {}
    )
    sup_profile = db.scalar(
        select(SupplierProfile)
        .where(SupplierProfile.id == batch_pre.supplier_profile_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    batch = db.scalar(
        select(SettlementBatch)
        .options(selectinload(SettlementBatch.line_items))
        .where(SettlementBatch.id == batch_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    assert sup_profile is not None and batch is not None

    if batch.status == SettlementStatus.SETTLED:
        db.commit()
        return _to_settlement_batch_out(db, batch=batch)

    if batch.status not in {SettlementStatus.APPROVED, SettlementStatus.FAILED}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Settlement batch must be approved or failed before processing (current: '{batch.status.value}').",
        )

    now = datetime.now(UTC)
    if payload.simulate_failure:
        batch.status = SettlementStatus.FAILED
        batch.failure_reason = payload.failure_reason or "Simulated payout rail failure."
        batch.failed_at = now
        record_audit_event(
            db,
            actor_user_id=admin_user.id,
            action="settlement_batch_failed",
            entity_type="settlement_batch",
            entity_id=batch.id,
            details={"reason": batch.failure_reason},
            ip_address=ip_address,
        )
        db.commit()
        return _to_settlement_batch_out(db, batch=batch)

    # Re-verify every single allocated sub-order under locks (prevents paying out an order refunded post-batch creation)
    for li in batch.line_items:
        so = sub_map.get(li.supplier_order_id)
        ord_row = order_map.get(li.order_id)
        if so is None or ord_row is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Allocated order or supplier sub-order missing.",
            )
        is_elig, _other_alloc, _rev_amt, sub_rem = _compute_supplier_order_settlement_eligibility(
            db,
            supplier_order=so,
            parent_order=ord_row,
            exclude_batch_id=batch.id,
        )
        if not is_elig or li.settled_amount > sub_rem:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Sub-order {so.sub_order_number} is no longer eligible for {li.settled_amount} "
                    f"(remaining payable: {sub_rem}; likely refunded or superseded)."
                ),
            )

    # Also verify aggregate supplier payable account covers the batch
    sup_acc = get_supplier_payable_account(
        db, supplier_profile_id=batch.supplier_profile_id, currency=batch.currency
    )
    cash_acc = get_platform_account(
        db, account_type=LedgerAccountType.ASSET_CASH_CLEARING, currency=batch.currency
    )
    credits = _q2(
        Decimal(
            db.scalar(
                select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
                    LedgerEntry.ledger_account_id == sup_acc.id,
                    LedgerEntry.entry_side == LedgerEntrySide.CREDIT,
                )
            )
            or 0
        )
    )
    debits = _q2(
        Decimal(
            db.scalar(
                select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
                    LedgerEntry.ledger_account_id == sup_acc.id,
                    LedgerEntry.entry_side == LedgerEntrySide.DEBIT,
                )
            )
            or 0
        )
    )
    current_payable = credits - debits
    if batch.total_net_amount > current_payable:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Supplier payable balance ({current_payable}) is insufficient for settlement ({batch.total_net_amount}).",
        )

    entries: list[dict] = []
    for li in batch.line_items:
        entries.append(
            {
                "account": sup_acc,
                "entry_side": LedgerEntrySide.DEBIT,
                "amount": li.settled_amount,
                "order_id": li.order_id,
                "supplier_order_id": li.supplier_order_id,
                "supplier_profile_id": batch.supplier_profile_id,
                "settlement_batch_id": batch.id,
            }
        )
    entries.append(
        {
            "account": cash_acc,
            "entry_side": LedgerEntrySide.CREDIT,
            "amount": batch.total_net_amount,
            "supplier_profile_id": batch.supplier_profile_id,
            "settlement_batch_id": batch.id,
        }
    )

    tx = post_balanced_ledger_transaction(
        db,
        transaction_type=LedgerTransactionType.SETTLEMENT_PAYOUT,
        reference_type="settlement_batch",
        reference_id=batch.id,
        idempotency_key=f"ledger:settlement:{batch.id}",
        currency=batch.currency,
        description=f"Supplier settlement payout {batch.batch_number}",
        entries=entries,
        created_by_user_id=admin_user.id,
    )

    batch.status = SettlementStatus.SETTLED
    batch.payout_reference = payload.payout_reference or f"PAYOUT-{batch.batch_number}"
    batch.failure_reason = None
    batch.processed_at = now
    batch.ledger_transaction_id = tx.id

    record_audit_event(
        db,
        actor_user_id=admin_user.id,
        action="settlement_batch_settled",
        entity_type="settlement_batch",
        entity_id=batch.id,
        details={
            "batch_number": batch.batch_number,
            "total_net_amount": str(batch.total_net_amount),
            "ledger_transaction_id": str(tx.id),
            "payout_reference": batch.payout_reference,
        },
        ip_address=ip_address,
    )
    db.commit()
    notification_service.notify_supplier_team(
        db,
        supplier_profile_id=batch.supplier_profile_id,
        event_type="settlement_status_changed",
        title=f"Settlement Batch {batch.batch_number} Settled",
        message=f"Payout {batch.payout_reference} ({batch.total_net_amount} {batch.currency}) has settled.",
        idempotency_key_prefix=f"settle_paid:{batch.id}",
        settings=get_settings(),
        entity_type="settlement_batch",
        entity_id=batch.id,
        action_url="/supplier/settlements",
    )
    db.commit()
    return _to_settlement_batch_out(db, batch=batch)


def cancel_settlement_batch(
    db: Session,
    *,
    batch_id: uuid.UUID,
    admin_user: User,
    reason: str,
    ip_address: str | None = None,
) -> SettlementBatchOut:
    batch = db.scalar(
        select(SettlementBatch)
        .options(selectinload(SettlementBatch.line_items))
        .where(SettlementBatch.id == batch_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if batch is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Settlement batch not found."
        )
    if batch.status == SettlementStatus.CANCELLED:
        db.commit()
        return _to_settlement_batch_out(db, batch=batch)
    if batch.status == SettlementStatus.SETTLED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Settled payout batch cannot be cancelled; post an explicit reversal entry instead.",
        )

    batch.status = SettlementStatus.CANCELLED
    batch.failure_reason = reason.strip()
    batch.cancelled_at = datetime.now(UTC)
    record_audit_event(
        db,
        actor_user_id=admin_user.id,
        action="settlement_batch_cancelled",
        entity_type="settlement_batch",
        entity_id=batch.id,
        details={"batch_number": batch.batch_number, "reason": batch.failure_reason},
        ip_address=ip_address,
    )
    db.commit()
    return _to_settlement_batch_out(db, batch=batch)


def list_settlement_batches(
    db: Session,
    *,
    supplier_profile_id: uuid.UUID | None = None,
    status_filter: SettlementStatus | None = None,
    page: int = 1,
    page_size: int = 20,
) -> SettlementBatchListResponse:
    filters = []
    if supplier_profile_id is not None:
        filters.append(SettlementBatch.supplier_profile_id == supplier_profile_id)
    if status_filter is not None:
        filters.append(SettlementBatch.status == status_filter)

    total = int(
        db.scalar(select(func.count(SettlementBatch.id)).where(*filters)) or 0
    )
    total_pages = max(1, math.ceil(total / page_size))

    batches = list(
        db.scalars(
            select(SettlementBatch)
            .options(selectinload(SettlementBatch.line_items))
            .where(*filters)
            .order_by(SettlementBatch.created_at.desc(), SettlementBatch.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return SettlementBatchListResponse(
        items=[_to_settlement_batch_out(db, batch=b) for b in batches],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )
