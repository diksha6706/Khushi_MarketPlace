"""Private business document metadata SQLAlchemy model."""

import enum
import uuid
from datetime import datetime
from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class DocumentType(str, enum.Enum):
    """Supported business onboarding document categories."""

    BUSINESS_REGISTRATION = "business_registration"
    TAX_CERTIFICATE = "tax_certificate"
    AUTHORIZED_SIGNATORY_ID = "authorized_signatory_id"
    ADDRESS_PROOF = "address_proof"
    OTHER = "other"


class DocumentReviewStatus(str, enum.Enum):
    """Verification status of an uploaded document."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class Document(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Metadata record for a private document stored in MinIO/AWS S3."""

    __tablename__ = "documents"

    business_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("business_accounts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    uploaded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    document_type: Mapped[DocumentType] = mapped_column(
        Enum(
            DocumentType,
            name="document_type",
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

    review_status: Mapped[DocumentReviewStatus] = mapped_column(
        Enum(
            DocumentReviewStatus,
            name="document_review_status",
            native_enum=False,
            length=32,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=DocumentReviewStatus.PENDING,
    )
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    business_account: Mapped["BusinessAccount"] = relationship(
        back_populates="documents"
    )
