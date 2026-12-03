"""Diamond enquiry and versioned supplier quotation SQLAlchemy models."""

import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class EnquiryType(str, enum.Enum):
    """Supported buyer enquiry categories."""

    GENERAL_ENQUIRY = "general_enquiry"
    PRICE_QUOTE = "price_quote"
    VIEWING_REQUEST = "viewing_request"
    BULK_PARCEL = "bulk_parcel"


class EnquiryStatus(str, enum.Enum):
    """Lifecycle states for a buyer diamond enquiry."""

    OPEN = "open"
    QUOTED = "quoted"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    EXPIRED = "expired"
    CLOSED = "closed"


class QuotationStatus(str, enum.Enum):
    """Lifecycle states for an immutable supplier quotation version."""

    ACTIVE = "active"
    SUPERSEDED = "superseded"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class DiamondEnquiry(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Structured buyer enquiry targeting a published diamond listing."""

    __tablename__ = "diamond_enquiries"
    __table_args__ = (
        CheckConstraint(
            "requested_quantity >= 1",
            name="ck_enquiry_requested_quantity_pos",
        ),
        CheckConstraint(
            "target_price_per_carat IS NULL OR target_price_per_carat > 0",
            name="ck_enquiry_target_price_pos",
        ),
        Index(
            "uq_active_personal_enquiry",
            "buyer_user_id",
            "diamond_id",
            unique=True,
            postgresql_where=text(
                "buyer_business_id IS NULL AND status IN ('open', 'quoted')"
            ),
        ),
        Index(
            "uq_active_b2b_enquiry",
            "buyer_business_id",
            "diamond_id",
            unique=True,
            postgresql_where=text(
                "buyer_business_id IS NOT NULL AND status IN ('open', 'quoted')"
            ),
        ),
        Index(
            "ix_diamond_enquiries_supplier_status",
            "supplier_profile_id",
            "status",
        ),
        Index(
            "ix_diamond_enquiries_buyer_status",
            "buyer_user_id",
            "status",
        ),
        Index(
            "ix_diamond_enquiries_buyer_business_status",
            "buyer_business_id",
            "status",
        ),
    )

    enquiry_code: Mapped[str] = mapped_column(
        String(24),
        unique=True,
        index=True,
        nullable=False,
    )
    diamond_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("diamonds.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    supplier_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_profiles.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    buyer_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    buyer_business_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("business_accounts.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )

    enquiry_type: Mapped[EnquiryType] = mapped_column(
        Enum(
            EnquiryType,
            name="enquiry_type",
            native_enum=False,
            length=32,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    requested_quantity: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
    )
    subject: Mapped[str] = mapped_column(String(160), nullable=False)
    buyer_notes: Mapped[str] = mapped_column(Text, nullable=False)
    target_price_per_carat: Mapped[Decimal | None] = mapped_column(
        Numeric(14, 4),
        nullable=True,
    )

    status: Mapped[EnquiryStatus] = mapped_column(
        Enum(
            EnquiryStatus,
            name="enquiry_status",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=EnquiryStatus.OPEN,
        index=True,
    )
    closed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    closed_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    declined_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    diamond: Mapped["Diamond"] = relationship()
    supplier_profile: Mapped["SupplierProfile"] = relationship()
    buyer_user: Mapped["User"] = relationship(foreign_keys=[buyer_user_id])
    buyer_business: Mapped["BusinessAccount | None"] = relationship()
    quotations: Mapped[list["DiamondQuotation"]] = relationship(
        back_populates="enquiry",
        order_by="DiamondQuotation.version.desc()",
        cascade="all, delete-orphan",
    )


class DiamondQuotation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Immutable supplier quotation version attached to an enquiry."""

    __tablename__ = "diamond_quotations"
    __table_args__ = (
        UniqueConstraint(
            "enquiry_id",
            "version",
            name="uq_quotation_enquiry_version",
        ),
        CheckConstraint("version >= 1", name="ck_quotation_version_pos"),
        CheckConstraint(
            "quoted_price_per_carat > 0",
            name="ck_quotation_price_per_carat_pos",
        ),
        CheckConstraint(
            "quoted_total_price > 0",
            name="ck_quotation_total_price_pos",
        ),
        Index(
            "uq_enquiry_single_active_quotation",
            "enquiry_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    enquiry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("diamond_enquiries.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    supplier_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    quoted_price_per_carat: Mapped[Decimal] = mapped_column(
        Numeric(14, 4), nullable=False
    )
    quoted_total_price: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False
    )
    valid_until: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    payment_terms: Mapped[str | None] = mapped_column(String(500), nullable=True)
    delivery_timeline: Mapped[str | None] = mapped_column(String(160), nullable=True)
    supplier_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[QuotationStatus] = mapped_column(
        Enum(
            QuotationStatus,
            name="quotation_status",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=QuotationStatus.ACTIVE,
        index=True,
    )
    responded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    buyer_response_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    responded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    enquiry: Mapped["DiamondEnquiry"] = relationship(back_populates="quotations")
