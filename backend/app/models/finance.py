"""Stage 5.2.3 Double-Entry Ledger, Commission Configuration, and Supplier Settlement models."""

from datetime import UTC, datetime
from decimal import Decimal
import enum
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class CommissionScope(str, enum.Enum):
    """Whether a commission rate applies platform-wide or overrides for one supplier."""

    PLATFORM_DEFAULT = "platform_default"
    SUPPLIER_OVERRIDE = "supplier_override"


class LedgerAccountType(str, enum.Enum):
    """Standard double-entry ledger account classification."""

    ASSET_CASH_CLEARING = "asset_cash_clearing"
    LIABILITY_SUPPLIER_PAYABLE = "liability_supplier_payable"
    REVENUE_PLATFORM_COMMISSION = "revenue_platform_commission"
    CONTRA_REFUND_CLEARING = "contra_refund_clearing"


class LedgerTransactionType(str, enum.Enum):
    """Financial event category represented by an immutable ledger journal."""

    PAYMENT_CAPTURE = "payment_capture"
    COMMISSION_RECOGNITION = "commission_recognition"
    REFUND_REVERSAL = "refund_reversal"
    COMMISSION_REVERSAL = "commission_reversal"
    SETTLEMENT_PAYOUT = "settlement_payout"
    SETTLEMENT_FAILURE_REVERSAL = "settlement_failure_reversal"
    MANUAL_ADJUSTMENT = "manual_adjustment"


class LedgerEntrySide(str, enum.Enum):
    """Double-entry debit or credit side."""

    DEBIT = "debit"
    CREDIT = "credit"


class SettlementStatus(str, enum.Enum):
    """Lifecycle states for a supplier settlement batch."""

    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    PROCESSING = "processing"
    SETTLED = "settled"
    FAILED = "failed"
    CANCELLED = "cancelled"


class CommissionConfig(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Versioned platform-default and supplier-specific commission rules."""

    __tablename__ = "commission_configs"
    __table_args__ = (
        CheckConstraint(
            "commission_rate >= 0 AND commission_rate < 1",
            name="ck_commission_config_rate_range",
        ),
        CheckConstraint(
            "(scope = 'platform_default' AND supplier_profile_id IS NULL) "
            "OR (scope = 'supplier_override' AND supplier_profile_id IS NOT NULL)",
            name="ck_commission_config_scope_target",
        ),
        Index(
            "uq_commission_active_platform_default",
            "scope",
            unique=True,
            postgresql_where=text(
                "scope = 'platform_default' AND is_active = true"
            ),
        ),
        Index(
            "uq_commission_active_supplier_override",
            "supplier_profile_id",
            unique=True,
            postgresql_where=text(
                "scope = 'supplier_override' AND is_active = true"
            ),
        ),
    )

    scope: Mapped[CommissionScope] = mapped_column(
        Enum(
            CommissionScope,
            name="commission_scope",
            native_enum=False,
            length=32,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        index=True,
    )
    supplier_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_profiles.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    commission_rate: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    effective_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    supplier_profile: Mapped["SupplierProfile | None"] = relationship()
    created_by_user: Mapped["User | None"] = relationship()


class LedgerAccount(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Named double-entry ledger account scoped cleanly per currency and optional supplier."""

    __tablename__ = "ledger_accounts"
    __table_args__ = (
        CheckConstraint(
            "(account_type = 'liability_supplier_payable' AND supplier_profile_id IS NOT NULL) "
            "OR (account_type != 'liability_supplier_payable')",
            name="ck_ledger_account_supplier_payable_owner",
        ),
        Index(
            "uq_ledger_account_supplier_currency",
            "supplier_profile_id",
            "currency",
            unique=True,
            postgresql_where=text(
                "account_type = 'liability_supplier_payable' AND supplier_profile_id IS NOT NULL"
            ),
        ),
    )

    code: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    account_type: Mapped[LedgerAccountType] = mapped_column(
        Enum(
            LedgerAccountType,
            name="ledger_account_type",
            native_enum=False,
            length=40,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        index=True,
    )
    supplier_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_profiles.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    supplier_profile: Mapped["SupplierProfile | None"] = relationship()
    entries: Mapped[list["LedgerEntry"]] = relationship(back_populates="ledger_account")


class LedgerTransaction(Base, UUIDPrimaryKeyMixin):
    """Immutable balanced double-entry accounting journal transaction."""

    __tablename__ = "ledger_transactions"

    transaction_type: Mapped[LedgerTransactionType] = mapped_column(
        Enum(
            LedgerTransactionType,
            name="ledger_transaction_type",
            native_enum=False,
            length=40,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        index=True,
    )
    reference_type: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    reference_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    description: Mapped[str] = mapped_column(Text, nullable=False)
    reversal_of_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ledger_transactions.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    posted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    entries: Mapped[list["LedgerEntry"]] = relationship(
        back_populates="ledger_transaction",
        order_by="LedgerEntry.created_at.asc()",
    )
    reversal_of_transaction: Mapped["LedgerTransaction | None"] = relationship(
        remote_side="LedgerTransaction.id"
    )
    created_by_user: Mapped["User | None"] = relationship()


class LedgerEntry(Base, UUIDPrimaryKeyMixin):
    """Immutable single debit or credit line belonging to a balanced LedgerTransaction."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_ledger_entry_amount_pos"),
        Index(
            "ix_ledger_entries_account_side",
            "ledger_account_id",
            "entry_side",
        ),
        Index(
            "ix_ledger_entries_supplier_order",
            "supplier_order_id",
            "ledger_account_id",
        ),
    )

    ledger_transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ledger_transactions.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    ledger_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ledger_accounts.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    entry_side: Mapped[LedgerEntrySide] = mapped_column(
        Enum(
            LedgerEntrySide,
            name="ledger_entry_side",
            native_enum=False,
            length=12,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")

    order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    supplier_order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_orders.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    supplier_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_profiles.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    payment_attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("payment_attempts.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    payment_refund_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("payment_refunds.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    settlement_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("settlement_batches.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    ledger_transaction: Mapped["LedgerTransaction"] = relationship(
        back_populates="entries"
    )
    ledger_account: Mapped["LedgerAccount"] = relationship(back_populates="entries")


class SettlementBatch(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Supplier payout batch grouping eligible delivered supplier sub-orders."""

    __tablename__ = "settlement_batches"
    __table_args__ = (
        CheckConstraint("total_gross_amount > 0", name="ck_settlement_gross_pos"),
        CheckConstraint("total_commission_amount >= 0", name="ck_settlement_comm_non_neg"),
        CheckConstraint("total_net_amount > 0", name="ck_settlement_net_pos"),
        CheckConstraint(
            "total_net_amount <= total_gross_amount",
            name="ck_settlement_net_le_gross",
        ),
        Index(
            "ix_settlement_batches_supplier_status",
            "supplier_profile_id",
            "status",
        ),
    )

    batch_number: Mapped[str] = mapped_column(
        String(40), unique=True, index=True, nullable=False
    )
    supplier_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_profiles.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    total_gross_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    total_commission_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False
    )
    total_net_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    status: Mapped[SettlementStatus] = mapped_column(
        Enum(
            SettlementStatus,
            name="settlement_status",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=SettlementStatus.PENDING_APPROVAL,
        index=True,
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False
    )
    payout_method: Mapped[str] = mapped_column(
        String(48), nullable=False, default="manual_bank_transfer_stub"
    )
    payout_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    failed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ledger_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ledger_transactions.id", ondelete="RESTRICT"),
        nullable=True,
    )

    supplier_profile: Mapped["SupplierProfile"] = relationship()
    line_items: Mapped[list["SettlementLineItem"]] = relationship(
        back_populates="settlement_batch",
        order_by="SettlementLineItem.created_at.asc()",
        cascade="all, delete-orphan",
    )
    ledger_transaction: Mapped["LedgerTransaction | None"] = relationship()


class SettlementLineItem(Base, UUIDPrimaryKeyMixin):
    """Allocation of settlement amount against a single eligible SupplierOrder."""

    __tablename__ = "settlement_line_items"
    __table_args__ = (
        UniqueConstraint(
            "settlement_batch_id",
            "supplier_order_id",
            name="uq_settlement_line_batch_sub_order",
        ),
        CheckConstraint(
            "supplier_order_net_amount > 0",
            name="ck_settlement_line_order_net_pos",
        ),
        CheckConstraint("settled_amount > 0", name="ck_settlement_line_settled_pos"),
        CheckConstraint(
            "settled_amount <= supplier_order_net_amount",
            name="ck_settlement_line_not_over_net",
        ),
    )

    settlement_batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("settlement_batches.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    supplier_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_orders.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    supplier_order_net_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False
    )
    settled_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    settlement_batch: Mapped["SettlementBatch"] = relationship(
        back_populates="line_items"
    )
    supplier_order: Mapped["SupplierOrder"] = relationship()
    order: Mapped["Order"] = relationship()
