"""add stage 5.2.3 finance ledger, commissions, settlements, order fulfilment, and notifications

Revision ID: f8a4d2e91b20
Revises: e7f3a1d84c10
Create Date: 2026-12-03 23:05:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "f8a4d2e91b20"
down_revision: Union[str, Sequence[str], None] = "e7f3a1d84c10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. SupplierOrder fulfilment tracking columns & OrderItem commission snapshot columns
    op.add_column(
        "supplier_orders",
        sa.Column("tracking_number", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "supplier_orders",
        sa.Column("carrier_name", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "supplier_orders",
        sa.Column("fulfilment_notes", sa.Text(), nullable=True),
    )
    op.add_column(
        "supplier_orders",
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "supplier_orders",
        sa.Column("packed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "supplier_orders",
        sa.Column("shipped_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "supplier_orders",
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "supplier_orders",
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.add_column(
        "order_items",
        sa.Column("commission_rate", sa.Numeric(precision=6, scale=4), nullable=True),
    )
    op.add_column(
        "order_items",
        sa.Column("commission_amount", sa.Numeric(precision=14, scale=2), nullable=True),
    )
    op.add_column(
        "order_items",
        sa.Column(
            "supplier_net_amount", sa.Numeric(precision=14, scale=2), nullable=True
        ),
    )
    op.create_check_constraint(
        "ck_order_item_commission_rate_range",
        "order_items",
        "commission_rate IS NULL OR (commission_rate >= 0 AND commission_rate < 1)",
    )
    op.create_check_constraint(
        "ck_order_item_commission_balance",
        "order_items",
        "(commission_amount IS NULL AND supplier_net_amount IS NULL) OR (commission_amount >= 0 AND supplier_net_amount >= 0 AND commission_amount + supplier_net_amount = line_total)",
    )

    # 2. Commission configuration table
    op.create_table(
        "commission_configs",
        sa.Column(
            "scope",
            sa.Enum(
                "platform_default",
                "supplier_override",
                name="commission_scope",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("supplier_profile_id", sa.UUID(), nullable=True),
        sa.Column("commission_rate", sa.Numeric(precision=6, scale=4), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "commission_rate >= 0 AND commission_rate < 1",
            name="ck_commission_config_rate_range",
        ),
        sa.CheckConstraint(
            "(scope = 'platform_default' AND supplier_profile_id IS NULL) OR (scope = 'supplier_override' AND supplier_profile_id IS NOT NULL)",
            name="ck_commission_config_scope_target",
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["supplier_profile_id"], ["supplier_profiles.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_commission_configs_scope", "commission_configs", ["scope"], unique=False
    )
    op.create_index(
        "ix_commission_configs_supplier_profile_id",
        "commission_configs",
        ["supplier_profile_id"],
        unique=False,
    )
    op.create_index(
        "uq_commission_active_platform_default",
        "commission_configs",
        ["scope"],
        unique=True,
        postgresql_where=sa.text("scope = 'platform_default' AND is_active = true"),
    )
    op.create_index(
        "uq_commission_active_supplier_override",
        "commission_configs",
        ["supplier_profile_id"],
        unique=True,
        postgresql_where=sa.text("scope = 'supplier_override' AND is_active = true"),
    )

    # 3. Ledger accounts & immutable ledger transactions
    op.create_table(
        "ledger_accounts",
        sa.Column("code", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column(
            "account_type",
            sa.Enum(
                "asset_cash_clearing",
                "liability_supplier_payable",
                "revenue_platform_commission",
                "contra_refund_clearing",
                name="ledger_account_type",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("supplier_profile_id", sa.UUID(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(account_type = 'liability_supplier_payable' AND supplier_profile_id IS NOT NULL) OR (account_type != 'liability_supplier_payable')",
            name="ck_ledger_account_supplier_payable_owner",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_profile_id"], ["supplier_profiles.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
    )
    op.create_index(
        "ix_ledger_accounts_account_type", "ledger_accounts", ["account_type"], unique=False
    )
    op.create_index("ix_ledger_accounts_code", "ledger_accounts", ["code"], unique=True)
    op.create_index(
        "ix_ledger_accounts_supplier_profile_id",
        "ledger_accounts",
        ["supplier_profile_id"],
        unique=False,
    )
    op.create_index(
        "uq_ledger_account_supplier_currency",
        "ledger_accounts",
        ["supplier_profile_id", "currency"],
        unique=True,
        postgresql_where=sa.text(
            "account_type = 'liability_supplier_payable' AND supplier_profile_id IS NOT NULL"
        ),
    )

    op.create_table(
        "ledger_transactions",
        sa.Column(
            "transaction_type",
            sa.Enum(
                "payment_capture",
                "commission_recognition",
                "refund_reversal",
                "commission_reversal",
                "settlement_payout",
                "settlement_failure_reversal",
                "manual_adjustment",
                name="ledger_transaction_type",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("reference_type", sa.String(length=48), nullable=False),
        sa.Column("reference_id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("reversal_of_transaction_id", sa.UUID(), nullable=True),
        sa.Column("created_by_user_id", sa.UUID(), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["reversal_of_transaction_id"], ["ledger_transactions.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index(
        "ix_ledger_transactions_reference_id",
        "ledger_transactions",
        ["reference_id"],
        unique=False,
    )
    op.create_index(
        "ix_ledger_transactions_reference_type",
        "ledger_transactions",
        ["reference_type"],
        unique=False,
    )
    op.create_index(
        "ix_ledger_transactions_reversal_of_transaction_id",
        "ledger_transactions",
        ["reversal_of_transaction_id"],
        unique=False,
    )
    op.create_index(
        "ix_ledger_transactions_transaction_type",
        "ledger_transactions",
        ["transaction_type"],
        unique=False,
    )

    # 4. Settlement batches & line items
    op.create_table(
        "settlement_batches",
        sa.Column("batch_number", sa.String(length=40), nullable=False),
        sa.Column("supplier_profile_id", sa.UUID(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("total_gross_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "total_commission_amount", sa.Numeric(precision=14, scale=2), nullable=False
        ),
        sa.Column("total_net_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending_approval",
                "approved",
                "processing",
                "settled",
                "failed",
                "cancelled",
                name="settlement_status",
                native_enum=False,
                length=24,
            ),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("payout_method", sa.String(length=48), nullable=False),
        sa.Column("payout_reference", sa.String(length=128), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", sa.UUID(), nullable=True),
        sa.Column("approved_by_user_id", sa.UUID(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ledger_transaction_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("total_gross_amount > 0", name="ck_settlement_gross_pos"),
        sa.CheckConstraint(
            "total_commission_amount >= 0", name="ck_settlement_comm_non_neg"
        ),
        sa.CheckConstraint("total_net_amount > 0", name="ck_settlement_net_pos"),
        sa.CheckConstraint(
            "total_net_amount <= total_gross_amount", name="ck_settlement_net_le_gross"
        ),
        sa.ForeignKeyConstraint(["approved_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["ledger_transaction_id"], ["ledger_transactions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["supplier_profile_id"], ["supplier_profiles.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("batch_number"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index(
        "ix_settlement_batches_batch_number",
        "settlement_batches",
        ["batch_number"],
        unique=True,
    )
    op.create_index(
        "ix_settlement_batches_status", "settlement_batches", ["status"], unique=False
    )
    op.create_index(
        "ix_settlement_batches_supplier_profile_id",
        "settlement_batches",
        ["supplier_profile_id"],
        unique=False,
    )
    op.create_index(
        "ix_settlement_batches_supplier_status",
        "settlement_batches",
        ["supplier_profile_id", "status"],
        unique=False,
    )

    op.create_table(
        "settlement_line_items",
        sa.Column("settlement_batch_id", sa.UUID(), nullable=False),
        sa.Column("supplier_order_id", sa.UUID(), nullable=False),
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "supplier_order_net_amount", sa.Numeric(precision=14, scale=2), nullable=False
        ),
        sa.Column("settled_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "supplier_order_net_amount > 0", name="ck_settlement_line_order_net_pos"
        ),
        sa.CheckConstraint("settled_amount > 0", name="ck_settlement_line_settled_pos"),
        sa.CheckConstraint(
            "settled_amount <= supplier_order_net_amount",
            name="ck_settlement_line_not_over_net",
        ),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["settlement_batch_id"], ["settlement_batches.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["supplier_order_id"], ["supplier_orders.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "settlement_batch_id",
            "supplier_order_id",
            name="uq_settlement_line_batch_sub_order",
        ),
    )
    op.create_index(
        "ix_settlement_line_items_order_id",
        "settlement_line_items",
        ["order_id"],
        unique=False,
    )
    op.create_index(
        "ix_settlement_line_items_settlement_batch_id",
        "settlement_line_items",
        ["settlement_batch_id"],
        unique=False,
    )
    op.create_index(
        "ix_settlement_line_items_supplier_order_id",
        "settlement_line_items",
        ["supplier_order_id"],
        unique=False,
    )

    # 5. Immutable double-entry ledger entries + PostgreSQL triggers
    op.create_table(
        "ledger_entries",
        sa.Column("ledger_transaction_id", sa.UUID(), nullable=False),
        sa.Column("ledger_account_id", sa.UUID(), nullable=False),
        sa.Column(
            "entry_side",
            sa.Enum(
                "debit",
                "credit",
                name="ledger_entry_side",
                native_enum=False,
                length=12,
            ),
            nullable=False,
        ),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("order_id", sa.UUID(), nullable=True),
        sa.Column("supplier_order_id", sa.UUID(), nullable=True),
        sa.Column("supplier_profile_id", sa.UUID(), nullable=True),
        sa.Column("payment_attempt_id", sa.UUID(), nullable=True),
        sa.Column("payment_refund_id", sa.UUID(), nullable=True),
        sa.Column("settlement_batch_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount > 0", name="ck_ledger_entry_amount_pos"),
        sa.ForeignKeyConstraint(
            ["ledger_account_id"], ["ledger_accounts.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["ledger_transaction_id"], ["ledger_transactions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["payment_attempt_id"], ["payment_attempts.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["payment_refund_id"], ["payment_refunds.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["settlement_batch_id"], ["settlement_batches.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["supplier_order_id"], ["supplier_orders.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["supplier_profile_id"], ["supplier_profiles.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ledger_entries_account_side",
        "ledger_entries",
        ["ledger_account_id", "entry_side"],
        unique=False,
    )
    op.create_index(
        "ix_ledger_entries_ledger_account_id",
        "ledger_entries",
        ["ledger_account_id"],
        unique=False,
    )
    op.create_index(
        "ix_ledger_entries_ledger_transaction_id",
        "ledger_entries",
        ["ledger_transaction_id"],
        unique=False,
    )
    op.create_index(
        "ix_ledger_entries_order_id", "ledger_entries", ["order_id"], unique=False
    )
    op.create_index(
        "ix_ledger_entries_payment_attempt_id",
        "ledger_entries",
        ["payment_attempt_id"],
        unique=False,
    )
    op.create_index(
        "ix_ledger_entries_payment_refund_id",
        "ledger_entries",
        ["payment_refund_id"],
        unique=False,
    )
    op.create_index(
        "ix_ledger_entries_settlement_batch_id",
        "ledger_entries",
        ["settlement_batch_id"],
        unique=False,
    )
    op.create_index(
        "ix_ledger_entries_supplier_order",
        "ledger_entries",
        ["supplier_order_id", "ledger_account_id"],
        unique=False,
    )
    op.create_index(
        "ix_ledger_entries_supplier_order_id",
        "ledger_entries",
        ["supplier_order_id"],
        unique=False,
    )
    op.create_index(
        "ix_ledger_entries_supplier_profile_id",
        "ledger_entries",
        ["supplier_profile_id"],
        unique=False,
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION khushi_prevent_ledger_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'Posted ledger transactions and entries are immutable; create a reversal entry instead.'
                USING ERRCODE = '22000';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_ledger_transactions_immutable
        BEFORE UPDATE OR DELETE ON ledger_transactions
        FOR EACH ROW EXECUTE FUNCTION khushi_prevent_ledger_mutation();
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_ledger_entries_immutable
        BEFORE UPDATE OR DELETE ON ledger_entries
        FOR EACH ROW EXECUTE FUNCTION khushi_prevent_ledger_mutation();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION khushi_assert_ledger_transaction_balanced()
        RETURNS trigger AS $$
        DECLARE
            total_debits NUMERIC(14,2);
            total_credits NUMERIC(14,2);
            entry_count INTEGER;
        BEGIN
            SELECT
                COALESCE(SUM(CASE WHEN entry_side = 'debit' THEN amount ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN entry_side = 'credit' THEN amount ELSE 0 END), 0),
                COUNT(*)
            INTO total_debits, total_credits, entry_count
            FROM ledger_entries
            WHERE ledger_transaction_id = NEW.ledger_transaction_id;

            IF entry_count = 0 OR total_debits <= 0 OR total_debits <> total_credits THEN
                RAISE EXCEPTION 'Unbalanced ledger transaction % (debits=%, credits=%).',
                    NEW.ledger_transaction_id, total_debits, total_credits
                    USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_ledger_entries_balanced
        AFTER INSERT ON ledger_entries
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION khushi_assert_ledger_transaction_balanced();
        """
    )

    # 6. Notifications & email delivery logs
    op.create_table(
        "notifications",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=True),
        sa.Column("entity_id", sa.UUID(), nullable=True),
        sa.Column("action_url", sa.String(length=255), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index(
        "ix_notifications_event_type", "notifications", ["event_type"], unique=False
    )
    op.create_index(
        "ix_notifications_is_read", "notifications", ["is_read"], unique=False
    )
    op.create_index(
        "ix_notifications_user_id", "notifications", ["user_id"], unique=False
    )
    op.create_index(
        "ix_notifications_user_read_created",
        "notifications",
        ["user_id", "is_read", "created_at"],
        unique=False,
    )

    op.create_table(
        "email_deliveries",
        sa.Column("notification_id", sa.UUID(), nullable=True),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("recipient_email", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "sent",
                "failed",
                "skipped_disabled",
                name="email_delivery_status",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "attempt_count >= 0", name="ck_email_delivery_attempt_count_non_neg"
        ),
        sa.ForeignKeyConstraint(
            ["notification_id"], ["notifications.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index(
        "ix_email_deliveries_event_type", "email_deliveries", ["event_type"], unique=False
    )
    op.create_index(
        "ix_email_deliveries_notification_id",
        "email_deliveries",
        ["notification_id"],
        unique=False,
    )
    op.create_index(
        "ix_email_deliveries_status", "email_deliveries", ["status"], unique=False
    )
    op.create_index(
        "ix_email_deliveries_status_created",
        "email_deliveries",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_email_deliveries_user_id", "email_deliveries", ["user_id"], unique=False
    )


def downgrade() -> None:
    op.drop_table("email_deliveries")
    op.drop_table("notifications")

    op.execute("DROP TRIGGER IF EXISTS trg_ledger_entries_balanced ON ledger_entries;")
    op.execute("DROP TRIGGER IF EXISTS trg_ledger_entries_immutable ON ledger_entries;")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_ledger_transactions_immutable ON ledger_transactions;"
    )
    op.execute("DROP FUNCTION IF EXISTS khushi_assert_ledger_transaction_balanced();")
    op.execute("DROP FUNCTION IF EXISTS khushi_prevent_ledger_mutation();")

    op.drop_table("ledger_entries")
    op.drop_table("settlement_line_items")
    op.drop_table("settlement_batches")
    op.drop_table("ledger_transactions")
    op.drop_table("ledger_accounts")
    op.drop_table("commission_configs")

    op.drop_constraint("ck_order_item_commission_balance", "order_items", type_="check")
    op.drop_constraint(
        "ck_order_item_commission_rate_range", "order_items", type_="check"
    )
    op.drop_column("order_items", "supplier_net_amount")
    op.drop_column("order_items", "commission_amount")
    op.drop_column("order_items", "commission_rate")

    op.drop_column("supplier_orders", "completed_at")
    op.drop_column("supplier_orders", "delivered_at")
    op.drop_column("supplier_orders", "shipped_at")
    op.drop_column("supplier_orders", "packed_at")
    op.drop_column("supplier_orders", "confirmed_at")
    op.drop_column("supplier_orders", "fulfilment_notes")
    op.drop_column("supplier_orders", "carrier_name")
    op.drop_column("supplier_orders", "tracking_number")
