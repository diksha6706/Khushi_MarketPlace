"""Supplier verification profile and supplier KYC document models."""

import enum
import uuid
from datetime import datetime
from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class SupplierVerificationStatus(str, enum.Enum):
    """Lifecycle status for supplier verification."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUSPENDED = "suspended"


class SupplierDocumentType(str, enum.Enum):
    """Supplier-specific KYC and trade verification document types."""

    TRADE_LICENSE = "trade_license"
    GEM_ASSOCIATION_MEMBERSHIP = "gem_association_membership"
    GST_PAN_KYC = "gst_pan_kyc"
    BENEFICIAL_OWNER_ID = "beneficial_owner_id"
    BANK_ACCOUNT_LETTER = "bank_account_letter"
    OTHER_KYC = "other_kyc"


class SupplierDocumentReviewStatus(str, enum.Enum):
    """Admin review state for a supplier KYC document."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class SupplierProfile(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Supplier-specific verification profile linked to a supplier BusinessAccount."""

    __tablename__ = "supplier_profiles"

    business_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("business_accounts.id", ondelete="CASCADE"),
        unique=True,
        index=True,
        nullable=False,
    )
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    years_in_business: Mapped[int | None] = mapped_column(Integer, nullable=True)
    specialties: Mapped[str | None] = mapped_column(String(500), nullable=True)
    origin_hub: Mapped[str | None] = mapped_column(String(150), nullable=True)
    trade_membership_body: Mapped[str | None] = mapped_column(String(150), nullable=True)
    trade_membership_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    kyc_summary_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    verification_status: Mapped[SupplierVerificationStatus] = mapped_column(
        Enum(
            SupplierVerificationStatus,
            name="supplier_verification_status",
            native_enum=False,
            length=32,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=SupplierVerificationStatus.PENDING,
        index=True,
    )
    submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    business_account: Mapped["BusinessAccount"] = relationship()
    kyc_documents: Mapped[list["SupplierDocument"]] = relationship(
        back_populates="supplier_profile",
        cascade="all, delete-orphan",
    )
    diamonds: Mapped[list["Diamond"]] = relationship(
        back_populates="supplier_profile",
        cascade="all, delete-orphan",
    )


class SupplierDocument(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Private supplier KYC document stored in MinIO/AWS S3."""

    __tablename__ = "supplier_documents"

    supplier_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_profiles.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    uploaded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    document_type: Mapped[SupplierDocumentType] = mapped_column(
        Enum(
            SupplierDocumentType,
            name="supplier_document_type",
            native_enum=False,
            length=48,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    storage_provider: Mapped[str] = mapped_column(String(16), nullable=False)
    bucket_name: Mapped[str] = mapped_column(String(128), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256_checksum: Mapped[str] = mapped_column(String(64), nullable=False)

    review_status: Mapped[SupplierDocumentReviewStatus] = mapped_column(
        Enum(
            SupplierDocumentReviewStatus,
            name="supplier_document_review_status",
            native_enum=False,
            length=32,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=SupplierDocumentReviewStatus.PENDING,
    )
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    supplier_profile: Mapped["SupplierProfile"] = relationship(
        back_populates="kyc_documents"
    )
