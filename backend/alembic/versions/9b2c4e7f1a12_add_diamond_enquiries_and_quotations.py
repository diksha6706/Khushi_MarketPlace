"""add diamond_enquiries and diamond_quotations tables with partial unique indexes

Revision ID: 9b2c4e7f1a12
Revises: 469eb940eccb
Create Date: 2026-12-03 16:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "9b2c4e7f1a12"
down_revision: Union[str, Sequence[str], None] = "469eb940eccb"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "diamond_enquiries",
        sa.Column("enquiry_code", sa.String(length=24), nullable=False),
        sa.Column("diamond_id", sa.UUID(), nullable=False),
        sa.Column("supplier_profile_id", sa.UUID(), nullable=False),
        sa.Column("buyer_user_id", sa.UUID(), nullable=False),
        sa.Column("buyer_business_id", sa.UUID(), nullable=True),
        sa.Column(
            "enquiry_type",
            sa.Enum(
                "general_enquiry",
                "price_quote",
                "viewing_request",
                "bulk_parcel",
                name="enquiry_type",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("requested_quantity", sa.Integer(), nullable=False),
        sa.Column("subject", sa.String(length=160), nullable=False),
        sa.Column("buyer_notes", sa.Text(), nullable=False),
        sa.Column(
            "target_price_per_carat",
            sa.Numeric(precision=14, scale=4),
            nullable=True,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "open",
                "quoted",
                "accepted",
                "declined",
                "expired",
                "closed",
                name="enquiry_status",
                native_enum=False,
                length=24,
            ),
            nullable=False,
        ),
        sa.Column("closed_by_user_id", sa.UUID(), nullable=True),
        sa.Column("closed_reason", sa.Text(), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("declined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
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
            "requested_quantity >= 1", name="ck_enquiry_requested_quantity_pos"
        ),
        sa.CheckConstraint(
            "target_price_per_carat IS NULL OR target_price_per_carat > 0",
            name="ck_enquiry_target_price_pos",
        ),
        sa.ForeignKeyConstraint(
            ["buyer_business_id"],
            ["business_accounts.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["buyer_user_id"],
            ["users.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["closed_by_user_id"],
            ["users.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["diamond_id"],
            ["diamonds.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_profile_id"],
            ["supplier_profiles.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_diamond_enquiries_buyer_business_id",
        "diamond_enquiries",
        ["buyer_business_id"],
        unique=False,
    )
    op.create_index(
        "ix_diamond_enquiries_buyer_status",
        "diamond_enquiries",
        ["buyer_user_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_diamond_enquiries_buyer_user_id",
        "diamond_enquiries",
        ["buyer_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_diamond_enquiries_diamond_id",
        "diamond_enquiries",
        ["diamond_id"],
        unique=False,
    )
    op.create_index(
        "ix_diamond_enquiries_enquiry_code",
        "diamond_enquiries",
        ["enquiry_code"],
        unique=True,
    )
    op.create_index(
        "ix_diamond_enquiries_status",
        "diamond_enquiries",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_diamond_enquiries_supplier_profile_id",
        "diamond_enquiries",
        ["supplier_profile_id"],
        unique=False,
    )
    op.create_index(
        "ix_diamond_enquiries_supplier_status",
        "diamond_enquiries",
        ["supplier_profile_id", "status"],
        unique=False,
    )
    op.create_index(
        "uq_active_personal_enquiry",
        "diamond_enquiries",
        ["buyer_user_id", "diamond_id"],
        unique=True,
        postgresql_where=sa.text(
            "buyer_business_id IS NULL AND status IN ('open', 'quoted')"
        ),
    )
    op.create_index(
        "uq_active_b2b_enquiry",
        "diamond_enquiries",
        ["buyer_business_id", "diamond_id"],
        unique=True,
        postgresql_where=sa.text(
            "buyer_business_id IS NOT NULL AND status IN ('open', 'quoted')"
        ),
    )

    op.create_table(
        "diamond_quotations",
        sa.Column("enquiry_id", sa.UUID(), nullable=False),
        sa.Column("supplier_user_id", sa.UUID(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "quoted_price_per_carat",
            sa.Numeric(precision=14, scale=4),
            nullable=False,
        ),
        sa.Column(
            "quoted_total_price",
            sa.Numeric(precision=14, scale=2),
            nullable=False,
        ),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payment_terms", sa.String(length=500), nullable=True),
        sa.Column("delivery_timeline", sa.String(length=160), nullable=True),
        sa.Column("supplier_notes", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "active",
                "superseded",
                "accepted",
                "declined",
                "expired",
                "cancelled",
                name="quotation_status",
                native_enum=False,
                length=24,
            ),
            nullable=False,
        ),
        sa.Column("responded_by_user_id", sa.UUID(), nullable=True),
        sa.Column("buyer_response_notes", sa.Text(), nullable=True),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("version >= 1", name="ck_quotation_version_pos"),
        sa.CheckConstraint(
            "quoted_price_per_carat > 0",
            name="ck_quotation_price_per_carat_pos",
        ),
        sa.CheckConstraint(
            "quoted_total_price > 0",
            name="ck_quotation_total_price_pos",
        ),
        sa.ForeignKeyConstraint(
            ["enquiry_id"],
            ["diamond_enquiries.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["responded_by_user_id"],
            ["users.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_user_id"],
            ["users.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "enquiry_id", "version", name="uq_quotation_enquiry_version"
        ),
    )
    op.create_index(
        "ix_diamond_quotations_enquiry_id",
        "diamond_quotations",
        ["enquiry_id"],
        unique=False,
    )
    op.create_index(
        "ix_diamond_quotations_status",
        "diamond_quotations",
        ["status"],
        unique=False,
    )
    op.create_index(
        "uq_enquiry_single_active_quotation",
        "diamond_quotations",
        ["enquiry_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_enquiry_single_active_quotation", table_name="diamond_quotations"
    )
    op.drop_index("ix_diamond_quotations_status", table_name="diamond_quotations")
    op.drop_index(
        "ix_diamond_quotations_enquiry_id", table_name="diamond_quotations"
    )
    op.drop_table("diamond_quotations")

    op.drop_index("uq_active_b2b_enquiry", table_name="diamond_enquiries")
    op.drop_index("uq_active_personal_enquiry", table_name="diamond_enquiries")
    op.drop_index(
        "ix_diamond_enquiries_supplier_status", table_name="diamond_enquiries"
    )
    op.drop_index(
        "ix_diamond_enquiries_supplier_profile_id",
        table_name="diamond_enquiries",
    )
    op.drop_index("ix_diamond_enquiries_status", table_name="diamond_enquiries")
    op.drop_index(
        "ix_diamond_enquiries_enquiry_code", table_name="diamond_enquiries"
    )
    op.drop_index(
        "ix_diamond_enquiries_diamond_id", table_name="diamond_enquiries"
    )
    op.drop_index(
        "ix_diamond_enquiries_buyer_user_id", table_name="diamond_enquiries"
    )
    op.drop_index(
        "ix_diamond_enquiries_buyer_status", table_name="diamond_enquiries"
    )
    op.drop_index(
        "ix_diamond_enquiries_buyer_business_id", table_name="diamond_enquiries"
    )
    op.drop_table("diamond_enquiries")
