"""add stage 5.2.1 orders, supplier sub-orders, items, and inventory reservations

Revision ID: d4e8b2c19f03
Revises: 9b2c4e7f1a12
Create Date: 2026-12-03 17:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "d4e8b2c19f03"
down_revision: Union[str, Sequence[str], None] = "9b2c4e7f1a12"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "diamonds",
        sa.Column(
            "quantity_reserved",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.create_check_constraint(
        "ck_diamond_quantity_available_non_neg",
        "diamonds",
        "quantity_available >= 0",
    )
    op.create_check_constraint(
        "ck_diamond_quantity_reserved_non_neg",
        "diamonds",
        "quantity_reserved >= 0",
    )
    op.create_check_constraint(
        "ck_diamond_reserved_lte_available",
        "diamonds",
        "quantity_reserved <= quantity_available",
    )

    op.create_index(
        "ix_diamond_enquiries_buyer_business_status",
        "diamond_enquiries",
        ["buyer_business_id", "status"],
        unique=False,
    )

    op.create_table(
        "orders",
        sa.Column("order_number", sa.String(length=32), nullable=False),
        sa.Column("buyer_user_id", sa.UUID(), nullable=False),
        sa.Column("buyer_business_id", sa.UUID(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("subtotal_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("tax_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("total_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "order_status",
            sa.Enum(
                "pending_payment",
                "confirmed",
                "partially_fulfilled",
                "fulfilled",
                "completed",
                "partially_cancelled",
                "cancelled",
                "requires_refund",
                name="order_status",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "payment_status",
            sa.Enum(
                "unpaid",
                "payment_pending",
                "authorized",
                "captured",
                "captured_late_pending_refund",
                "failed",
                "expired",
                "refund_pending",
                "partially_refunded",
                "refunded",
                name="order_payment_status",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column(
            "shipping_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "reservation_expires_at", sa.DateTime(timezone=True), nullable=False
        ),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by_user_id", sa.UUID(), nullable=True),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("subtotal_amount > 0", name="ck_order_subtotal_pos"),
        sa.CheckConstraint("tax_amount >= 0", name="ck_order_tax_non_neg"),
        sa.CheckConstraint("total_amount > 0", name="ck_order_total_pos"),
        sa.CheckConstraint(
            "subtotal_amount + tax_amount = total_amount",
            name="ck_order_total_balance",
        ),
        sa.ForeignKeyConstraint(
            ["buyer_business_id"], ["business_accounts.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["buyer_user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["cancelled_by_user_id"], ["users.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "buyer_user_id",
            "idempotency_key",
            name="uq_order_buyer_idempotency_key",
        ),
    )
    op.create_index("ix_orders_buyer_business_id", "orders", ["buyer_business_id"], unique=False)
    op.create_index(
        "ix_orders_buyer_business_status",
        "orders",
        ["buyer_business_id", "order_status"],
        unique=False,
    )
    op.create_index("ix_orders_buyer_user_id", "orders", ["buyer_user_id"], unique=False)
    op.create_index(
        "ix_orders_buyer_user_status",
        "orders",
        ["buyer_user_id", "order_status"],
        unique=False,
    )
    op.create_index("ix_orders_order_number", "orders", ["order_number"], unique=True)
    op.create_index("ix_orders_order_status", "orders", ["order_status"], unique=False)
    op.create_index("ix_orders_payment_status", "orders", ["payment_status"], unique=False)
    op.create_index(
        "ix_orders_pending_expiry",
        "orders",
        ["reservation_expires_at"],
        unique=False,
        postgresql_where=sa.text("order_status = 'pending_payment'"),
    )

    op.create_table(
        "supplier_orders",
        sa.Column("sub_order_number", sa.String(length=36), nullable=False),
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("supplier_profile_id", sa.UUID(), nullable=False),
        sa.Column(
            "fulfilment_status",
            sa.Enum(
                "pending_payment",
                "awaiting_confirmation",
                "confirmed",
                "packed",
                "shipped",
                "delivered",
                "completed",
                "cancelled",
                "disputed",
                "refund_approved",
                "refunded",
                name="supplier_fulfilment_status",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("gross_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("commission_rate", sa.Numeric(precision=6, scale=4), nullable=False),
        sa.Column("commission_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("supplier_net_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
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
        sa.CheckConstraint("gross_amount > 0", name="ck_supplier_order_gross_pos"),
        sa.CheckConstraint(
            "commission_rate >= 0 AND commission_rate < 1",
            name="ck_supplier_order_commission_rate_range",
        ),
        sa.CheckConstraint(
            "commission_amount >= 0", name="ck_supplier_order_commission_non_neg"
        ),
        sa.CheckConstraint(
            "supplier_net_amount >= 0", name="ck_supplier_order_net_non_neg"
        ),
        sa.CheckConstraint(
            "commission_amount + supplier_net_amount = gross_amount",
            name="ck_supplier_order_commission_balance",
        ),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["supplier_profile_id"], ["supplier_profiles.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "order_id",
            "supplier_profile_id",
            name="uq_supplier_order_parent_supplier",
        ),
    )
    op.create_index(
        "ix_supplier_orders_fulfilment_status",
        "supplier_orders",
        ["fulfilment_status"],
        unique=False,
    )
    op.create_index("ix_supplier_orders_order_id", "supplier_orders", ["order_id"], unique=False)
    op.create_index(
        "ix_supplier_orders_sub_order_number",
        "supplier_orders",
        ["sub_order_number"],
        unique=True,
    )
    op.create_index(
        "ix_supplier_orders_supplier_profile_id",
        "supplier_orders",
        ["supplier_profile_id"],
        unique=False,
    )
    op.create_index(
        "ix_supplier_orders_supplier_status",
        "supplier_orders",
        ["supplier_profile_id", "fulfilment_status"],
        unique=False,
    )

    op.create_table(
        "order_items",
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("supplier_order_id", sa.UUID(), nullable=False),
        sa.Column("diamond_id", sa.UUID(), nullable=False),
        sa.Column(
            "source_type",
            sa.Enum(
                "catalogue",
                "quotation",
                name="order_item_source_type",
                native_enum=False,
                length=24,
            ),
            nullable=False,
        ),
        sa.Column("enquiry_id", sa.UUID(), nullable=True),
        sa.Column("quotation_id", sa.UUID(), nullable=True),
        sa.Column("sku_snapshot", sa.String(length=64), nullable=False),
        sa.Column("title_snapshot", sa.String(length=255), nullable=False),
        sa.Column("origin_type_snapshot", sa.String(length=24), nullable=False),
        sa.Column("shape_snapshot", sa.String(length=24), nullable=False),
        sa.Column("carat_snapshot", sa.Numeric(precision=7, scale=3), nullable=False),
        sa.Column("color_snapshot", sa.String(length=16), nullable=False),
        sa.Column("clarity_snapshot", sa.String(length=16), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "unit_price_per_carat", sa.Numeric(precision=14, scale=4), nullable=False
        ),
        sa.Column("unit_total_price", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("line_total", sa.Numeric(precision=14, scale=2), nullable=False),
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
            "(source_type = 'catalogue' AND enquiry_id IS NULL AND quotation_id IS NULL) "
            "OR (source_type = 'quotation' AND enquiry_id IS NOT NULL AND quotation_id IS NOT NULL)",
            name="ck_order_item_source_consistency",
        ),
        sa.CheckConstraint("quantity >= 1", name="ck_order_item_qty_pos"),
        sa.CheckConstraint("unit_price_per_carat > 0", name="ck_order_item_ppc_pos"),
        sa.CheckConstraint("unit_total_price > 0", name="ck_order_item_unit_total_pos"),
        sa.CheckConstraint("line_total > 0", name="ck_order_item_line_total_pos"),
        sa.ForeignKeyConstraint(["diamond_id"], ["diamonds.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["enquiry_id"], ["diamond_enquiries.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["quotation_id"], ["diamond_quotations.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["supplier_order_id"], ["supplier_orders.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "order_id",
            "diamond_id",
            name="uq_order_item_order_diamond",
        ),
    )
    op.create_index("ix_order_items_diamond_id", "order_items", ["diamond_id"], unique=False)
    op.create_index("ix_order_items_enquiry_id", "order_items", ["enquiry_id"], unique=False)
    op.create_index("ix_order_items_order_id", "order_items", ["order_id"], unique=False)
    op.create_index("ix_order_items_quotation_id", "order_items", ["quotation_id"], unique=False)
    op.create_index(
        "ix_order_items_supplier_order_id",
        "order_items",
        ["supplier_order_id"],
        unique=False,
    )
    op.create_index(
        "uq_order_item_quotation_once",
        "order_items",
        ["quotation_id"],
        unique=True,
        postgresql_where=sa.text("quotation_id IS NOT NULL"),
    )

    op.create_table(
        "inventory_reservations",
        sa.Column("diamond_id", sa.UUID(), nullable=False),
        sa.Column("order_id", sa.UUID(), nullable=False),
        sa.Column("order_item_id", sa.UUID(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "active",
                "consumed",
                "released",
                "expired",
                name="reservation_status",
                native_enum=False,
                length=24,
            ),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("quantity >= 1", name="ck_reservation_qty_pos"),
        sa.ForeignKeyConstraint(["diamond_id"], ["diamonds.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["order_item_id"], ["order_items.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("order_item_id"),
    )
    op.create_index(
        "ix_inventory_reservations_active_exp",
        "inventory_reservations",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index(
        "ix_inventory_reservations_diamond_id",
        "inventory_reservations",
        ["diamond_id"],
        unique=False,
    )
    op.create_index(
        "ix_inventory_reservations_diamond_status",
        "inventory_reservations",
        ["diamond_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_inventory_reservations_order_id",
        "inventory_reservations",
        ["order_id"],
        unique=False,
    )
    op.create_index(
        "ix_inventory_reservations_status",
        "inventory_reservations",
        ["status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_inventory_reservations_status", table_name="inventory_reservations")
    op.drop_index("ix_inventory_reservations_order_id", table_name="inventory_reservations")
    op.drop_index("ix_inventory_reservations_diamond_status", table_name="inventory_reservations")
    op.drop_index("ix_inventory_reservations_diamond_id", table_name="inventory_reservations")
    op.drop_index("ix_inventory_reservations_active_exp", table_name="inventory_reservations")
    op.drop_table("inventory_reservations")

    op.drop_index("uq_order_item_quotation_once", table_name="order_items")
    op.drop_index("ix_order_items_supplier_order_id", table_name="order_items")
    op.drop_index("ix_order_items_quotation_id", table_name="order_items")
    op.drop_index("ix_order_items_order_id", table_name="order_items")
    op.drop_index("ix_order_items_enquiry_id", table_name="order_items")
    op.drop_index("ix_order_items_diamond_id", table_name="order_items")
    op.drop_table("order_items")

    op.drop_index("ix_supplier_orders_supplier_status", table_name="supplier_orders")
    op.drop_index("ix_supplier_orders_supplier_profile_id", table_name="supplier_orders")
    op.drop_index("ix_supplier_orders_sub_order_number", table_name="supplier_orders")
    op.drop_index("ix_supplier_orders_order_id", table_name="supplier_orders")
    op.drop_index("ix_supplier_orders_fulfilment_status", table_name="supplier_orders")
    op.drop_table("supplier_orders")

    op.drop_index("ix_orders_pending_expiry", table_name="orders")
    op.drop_index("ix_orders_payment_status", table_name="orders")
    op.drop_index("ix_orders_order_status", table_name="orders")
    op.drop_index("ix_orders_order_number", table_name="orders")
    op.drop_index("ix_orders_buyer_user_status", table_name="orders")
    op.drop_index("ix_orders_buyer_user_id", table_name="orders")
    op.drop_index("ix_orders_buyer_business_status", table_name="orders")
    op.drop_index("ix_orders_buyer_business_id", table_name="orders")
    op.drop_table("orders")

    op.drop_index(
        "ix_diamond_enquiries_buyer_business_status",
        table_name="diamond_enquiries",
    )

    op.drop_constraint("ck_diamond_reserved_lte_available", "diamonds", type_="check")
    op.drop_constraint("ck_diamond_quantity_reserved_non_neg", "diamonds", type_="check")
    op.drop_constraint("ck_diamond_quantity_available_non_neg", "diamonds", type_="check")
    op.drop_column("diamonds", "quantity_reserved")
