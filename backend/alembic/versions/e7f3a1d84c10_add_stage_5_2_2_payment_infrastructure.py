"""add stage 5.2.2 payment attempts, webhook events, and payment refunds

Revision ID: e7f3a1d84c10
Revises: d4e8b2c19f03
Create Date: 2026-12-03 18:38:55.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "e7f3a1d84c10"
down_revision: Union[str, Sequence[str], None] = "d4e8b2c19f03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "payment_attempts",
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("buyer_user_id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("captured_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("captured_currency", sa.String(length=3), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "initiated",
                "pending_customer_action",
                "authorized",
                "captured",
                "capture_anomaly",
                "failed",
                "expired",
                "superseded",
                "cancelled",
                name="payment_attempt_status",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("provider_order_id", sa.String(length=128), nullable=True),
        sa.Column("provider_payment_id", sa.String(length=128), nullable=True),
        sa.Column(
            "client_action_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("anomaly_reason", sa.Text(), nullable=True),
        sa.Column("initiated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("authorized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("amount > 0", name="ck_payment_attempt_amount_pos"),
        sa.CheckConstraint(
            "captured_amount IS NULL OR captured_amount > 0",
            name="ck_payment_attempt_captured_amount_pos",
        ),
        sa.ForeignKeyConstraint(["buyer_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "order_id",
            "idempotency_key",
            name="uq_payment_attempt_order_idempotency",
        ),
    )
    op.create_index(
        "ix_payment_attempts_buyer_user_id",
        "payment_attempts",
        ["buyer_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_payment_attempts_order_id",
        "payment_attempts",
        ["order_id"],
        unique=False,
    )
    op.create_index(
        "ix_payment_attempts_order_status",
        "payment_attempts",
        ["order_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_payment_attempts_status",
        "payment_attempts",
        ["status"],
        unique=False,
    )
    op.create_index(
        "uq_payment_attempt_provider_order",
        "payment_attempts",
        ["provider", "provider_order_id"],
        unique=True,
        postgresql_where=sa.text("provider_order_id IS NOT NULL"),
    )
    op.create_index(
        "uq_payment_attempt_provider_payment",
        "payment_attempts",
        ["provider", "provider_payment_id"],
        unique=True,
        postgresql_where=sa.text("provider_payment_id IS NOT NULL"),
    )
    op.create_index(
        "uq_payment_attempt_single_in_flight",
        "payment_attempts",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('initiated', 'pending_customer_action', 'authorized')"
        ),
    )

    op.create_table(
        "payment_webhook_events",
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("provider_event_id", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("payment_attempt_id", sa.UUID(), nullable=True),
        sa.Column("order_id", sa.UUID(), nullable=True),
        sa.Column("signature_verified", sa.Boolean(), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "sanitized_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "processing_status",
            sa.Enum(
                "received",
                "processed",
                "ignored",
                "unmatched",
                "failed",
                name="payment_webhook_processing_status",
                native_enum=False,
                length=24,
            ),
            nullable=False,
        ),
        sa.Column("processing_error", sa.Text(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["payment_attempt_id"], ["payment_attempts.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider",
            "provider_event_id",
            name="uq_webhook_provider_event",
        ),
    )
    op.create_index(
        "ix_payment_webhook_events_event_type",
        "payment_webhook_events",
        ["event_type"],
        unique=False,
    )
    op.create_index(
        "ix_payment_webhook_events_order_id",
        "payment_webhook_events",
        ["order_id"],
        unique=False,
    )
    op.create_index(
        "ix_payment_webhook_events_payment_attempt_id",
        "payment_webhook_events",
        ["payment_attempt_id"],
        unique=False,
    )
    op.create_index(
        "ix_payment_webhook_events_processing_status",
        "payment_webhook_events",
        ["processing_status"],
        unique=False,
    )
    op.create_index(
        "ix_payment_webhook_events_provider_status",
        "payment_webhook_events",
        ["provider", "processing_status"],
        unique=False,
    )

    op.create_table(
        "payment_refunds",
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("payment_attempt_id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "processing",
                "succeeded",
                "failed",
                "requires_manual_intervention",
                name="payment_refund_status",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("provider_refund_id", sa.String(length=128), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("last_dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("initiated_by_user_id", sa.UUID(), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("amount > 0", name="ck_payment_refund_amount_pos"),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name="ck_payment_refund_attempt_count_non_neg",
        ),
        sa.ForeignKeyConstraint(
            ["initiated_by_user_id"], ["users.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["payment_attempt_id"], ["payment_attempts.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
        sa.UniqueConstraint(
            "payment_attempt_id",
            "reason",
            name="uq_refund_attempt_reason",
        ),
    )
    op.create_index(
        "ix_payment_refunds_order_id",
        "payment_refunds",
        ["order_id"],
        unique=False,
    )
    op.create_index(
        "ix_payment_refunds_order_status",
        "payment_refunds",
        ["order_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_payment_refunds_payment_attempt_id",
        "payment_refunds",
        ["payment_attempt_id"],
        unique=False,
    )
    op.create_index(
        "ix_payment_refunds_status",
        "payment_refunds",
        ["status"],
        unique=False,
    )
    op.create_index(
        "uq_payment_refund_provider_id",
        "payment_refunds",
        ["provider", "provider_refund_id"],
        unique=True,
        postgresql_where=sa.text("provider_refund_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_payment_refund_provider_id", table_name="payment_refunds")
    op.drop_index("ix_payment_refunds_status", table_name="payment_refunds")
    op.drop_index("ix_payment_refunds_payment_attempt_id", table_name="payment_refunds")
    op.drop_index("ix_payment_refunds_order_status", table_name="payment_refunds")
    op.drop_index("ix_payment_refunds_order_id", table_name="payment_refunds")
    op.drop_table("payment_refunds")

    op.drop_index(
        "ix_payment_webhook_events_provider_status",
        table_name="payment_webhook_events",
    )
    op.drop_index(
        "ix_payment_webhook_events_processing_status",
        table_name="payment_webhook_events",
    )
    op.drop_index(
        "ix_payment_webhook_events_payment_attempt_id",
        table_name="payment_webhook_events",
    )
    op.drop_index(
        "ix_payment_webhook_events_order_id", table_name="payment_webhook_events"
    )
    op.drop_index(
        "ix_payment_webhook_events_event_type", table_name="payment_webhook_events"
    )
    op.drop_table("payment_webhook_events")

    op.drop_index("uq_payment_attempt_single_in_flight", table_name="payment_attempts")
    op.drop_index("uq_payment_attempt_provider_payment", table_name="payment_attempts")
    op.drop_index("uq_payment_attempt_provider_order", table_name="payment_attempts")
    op.drop_index("ix_payment_attempts_status", table_name="payment_attempts")
    op.drop_index("ix_payment_attempts_order_status", table_name="payment_attempts")
    op.drop_index("ix_payment_attempts_order_id", table_name="payment_attempts")
    op.drop_index("ix_payment_attempts_buyer_user_id", table_name="payment_attempts")
    op.drop_table("payment_attempts")
