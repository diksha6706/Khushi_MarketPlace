"""Stage 5.2.3 Financial Ledger, Commission Configuration, and Supplier Settlement schemas."""

from datetime import datetime
from decimal import Decimal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.finance import (
    CommissionScope,
    LedgerAccountType,
    LedgerEntrySide,
    LedgerTransactionType,
    SettlementStatus,
)


class CommissionConfigUpsertRequest(BaseModel):
    """Admin request to set platform-default or supplier-specific commission rate."""

    model_config = ConfigDict(extra="forbid")

    scope: CommissionScope
    supplier_profile_id: uuid.UUID | None = None
    commission_rate: Decimal = Field(ge=Decimal("0.0000"), lt=Decimal("1.0000"))
    notes: str | None = Field(default=None, max_length=500)


class CommissionConfigOut(BaseModel):
    """Commission rule representation."""

    id: uuid.UUID
    scope: CommissionScope
    supplier_profile_id: uuid.UUID | None
    supplier_display_name: str | None = None
    commission_rate: Decimal
    is_active: bool
    effective_from: datetime
    notes: str | None
    created_by_user_id: uuid.UUID | None
    created_at: datetime


class CommissionReportRowOut(BaseModel):
    """Immutable historical commission snapshot per supplier sub-order."""

    supplier_order_id: uuid.UUID
    sub_order_number: str
    order_id: uuid.UUID
    order_number: str
    supplier_profile_id: uuid.UUID
    supplier_display_name: str
    currency: str
    gross_amount: Decimal
    commission_rate: Decimal
    commission_amount: Decimal
    supplier_net_amount: Decimal
    payment_status: str
    fulfilment_status: str
    created_at: datetime


class LedgerAccountBalanceOut(BaseModel):
    """Trial balance summary per ledger account."""

    account_id: uuid.UUID
    code: str
    name: str
    account_type: LedgerAccountType
    supplier_profile_id: uuid.UUID | None
    currency: str
    total_debits: Decimal
    total_credits: Decimal
    net_balance: Decimal


class LedgerEntryOut(BaseModel):
    """Single immutable double-entry ledger line."""

    id: uuid.UUID
    ledger_transaction_id: uuid.UUID
    ledger_account_id: uuid.UUID
    account_code: str
    account_type: LedgerAccountType
    entry_side: LedgerEntrySide
    amount: Decimal
    currency: str
    order_id: uuid.UUID | None
    supplier_order_id: uuid.UUID | None
    supplier_profile_id: uuid.UUID | None
    payment_attempt_id: uuid.UUID | None
    payment_refund_id: uuid.UUID | None
    settlement_batch_id: uuid.UUID | None
    created_at: datetime


class LedgerTransactionOut(BaseModel):
    """Immutable balanced ledger transaction with all entries."""

    id: uuid.UUID
    transaction_type: LedgerTransactionType
    reference_type: str
    reference_id: uuid.UUID
    idempotency_key: str
    currency: str
    description: str
    reversal_of_transaction_id: uuid.UUID | None
    posted_at: datetime
    created_at: datetime
    total_debits: Decimal
    total_credits: Decimal
    entries: list[LedgerEntryOut]


class LedgerTransactionListResponse(BaseModel):
    """Paginated ledger transactions response."""

    items: list[LedgerTransactionOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class FinancialReconciliationReportOut(BaseModel):
    """Platform-wide reconciliation comparing captured payments, refunds, ledger balances, and settlements."""

    currency: str
    is_balanced: bool
    total_ledger_debits: Decimal
    total_ledger_credits: Decimal
    total_captured_orders: Decimal
    total_refunds_succeeded: Decimal
    total_commission_recognized: Decimal
    total_supplier_payable_remaining: Decimal
    total_settled_payouts: Decimal
    total_pending_settlements: Decimal
    accounts: list[LedgerAccountBalanceOut]


class EligibleSupplierOrderOut(BaseModel):
    """Delivered paid sub-order with remaining settleable payable balance."""

    supplier_order_id: uuid.UUID
    sub_order_number: str
    order_id: uuid.UUID
    order_number: str
    currency: str
    gross_amount: Decimal
    commission_amount: Decimal
    supplier_net_amount: Decimal
    already_allocated_or_settled: Decimal
    reversed_amount: Decimal
    eligible_remaining: Decimal
    delivered_at: datetime | None


class SupplierEarningsSummaryOut(BaseModel):
    """Supplier-scoped earnings, commission breakdown, payable balance, and eligible sub-orders."""

    supplier_profile_id: uuid.UUID
    supplier_display_name: str
    currency: str
    active_commission_rate: Decimal
    total_gross_captured: Decimal
    total_commission_deducted: Decimal
    total_net_earned: Decimal
    total_refund_reversed: Decimal
    total_settled_payouts: Decimal
    pending_settlement_amount: Decimal
    available_payable_balance: Decimal
    eligible_for_settlement_amount: Decimal
    eligible_orders: list[EligibleSupplierOrderOut]


class SettlementAllocationIn(BaseModel):
    """Optional explicit allocation against one eligible supplier sub-order."""

    model_config = ConfigDict(extra="forbid")

    supplier_order_id: uuid.UUID
    amount: Decimal | None = Field(default=None, gt=Decimal("0.00"))


class SettlementBatchCreateRequest(BaseModel):
    """Admin request creating a supplier settlement batch."""

    model_config = ConfigDict(extra="forbid")

    supplier_profile_id: uuid.UUID
    currency: str = Field(default="INR", min_length=3, max_length=3)
    allocations: list[SettlementAllocationIn] = Field(min_length=1, max_length=100)
    payout_method: str = Field(default="manual_bank_transfer_stub", max_length=48)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("currency")
    @classmethod
    def norm_currency(cls, val: str) -> str:
        return val.strip().upper()


class SettlementProcessRequest(BaseModel):
    """Admin request executing or failing an approved settlement batch."""

    model_config = ConfigDict(extra="forbid")

    payout_reference: str | None = Field(default=None, max_length=128)
    simulate_failure: bool = False
    failure_reason: str | None = Field(default=None, max_length=500)


class SettlementCancelRequest(BaseModel):
    """Admin request cancelling an unsettled settlement batch."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=500)


class SettlementLineItemOut(BaseModel):
    """Single supplier sub-order allocation inside a settlement batch."""

    id: uuid.UUID
    supplier_order_id: uuid.UUID
    sub_order_number: str | None = None
    order_id: uuid.UUID
    currency: str
    supplier_order_net_amount: Decimal
    settled_amount: Decimal
    created_at: datetime


class SettlementBatchOut(BaseModel):
    """Full settlement batch representation."""

    id: uuid.UUID
    batch_number: str
    supplier_profile_id: uuid.UUID
    supplier_display_name: str | None = None
    currency: str
    total_gross_amount: Decimal
    total_commission_amount: Decimal
    total_net_amount: Decimal
    status: SettlementStatus
    payout_method: str
    payout_reference: str | None
    failure_reason: str | None
    notes: str | None
    approved_by_user_id: uuid.UUID | None
    approved_at: datetime | None
    processed_at: datetime | None
    failed_at: datetime | None
    cancelled_at: datetime | None
    ledger_transaction_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    line_items: list[SettlementLineItemOut]


class SettlementBatchListResponse(BaseModel):
    """Paginated settlement batches response."""

    items: list[SettlementBatchOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class AdminAuditLogOut(BaseModel):
    """Sanitized platform audit log record."""

    id: uuid.UUID
    actor_user_id: uuid.UUID | None
    action: str
    entity_type: str
    entity_id: uuid.UUID
    details: dict
    ip_address: str | None
    created_at: datetime


class AdminAuditLogListResponse(BaseModel):
    """Paginated audit log query response."""

    items: list[AdminAuditLogOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class AdminMarketplaceMetricsOut(BaseModel):
    """Real PostgreSQL-derived marketplace operational and financial metrics."""

    users_total: int
    customers_total: int
    suppliers_total: int
    approved_suppliers: int
    pending_suppliers: int
    approved_b2b_buyers: int
    pending_b2b_buyers: int
    published_diamonds: int
    pending_diamond_reviews: int
    enquiries_total: int
    orders_total: int
    confirmed_or_fulfilled_orders: int
    requires_refund_orders: int
    pending_refunds_or_anomalies: int
    pending_settlements_count: int
    total_captured_gmv_inr: Decimal
    total_commission_recognized_inr: Decimal
