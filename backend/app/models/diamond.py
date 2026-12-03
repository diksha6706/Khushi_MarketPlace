"""Diamond catalogue, multi-certificate, and media SQLAlchemy models."""

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class DiamondOrigin(str, enum.Enum):
    """Diamond origin classification."""

    NATURAL = "natural"
    LAB_GROWN = "lab_grown"


class DiamondShape(str, enum.Enum):
    """Standard diamond shapes."""

    ROUND = "round"
    PRINCESS = "princess"
    EMERALD = "emerald"
    ASSCHER = "asscher"
    OVAL = "oval"
    MARQUISE = "marquise"
    PEAR = "pear"
    RADIANT = "radiant"
    CUSHION = "cushion"
    HEART = "heart"


class DiamondGrade(str, enum.Enum):
    """Grading scale for cut, polish, and symmetry."""

    IDEAL = "ideal"
    EXCELLENT = "excellent"
    VERY_GOOD = "very_good"
    GOOD = "good"
    FAIR = "fair"
    POOR = "poor"


class DiamondColor(str, enum.Enum):
    """GIA-aligned color grades."""

    D = "D"
    E = "E"
    F = "F"
    G = "G"
    H = "H"
    I = "I"
    J = "J"
    K = "K"
    L = "L"
    M = "M"
    FANCY = "FANCY"


class DiamondClarity(str, enum.Enum):
    """GIA-aligned clarity grades."""

    FL = "FL"
    IF = "IF"
    VVS1 = "VVS1"
    VVS2 = "VVS2"
    VS1 = "VS1"
    VS2 = "VS2"
    SI1 = "SI1"
    SI2 = "SI2"
    I1 = "I1"
    I2 = "I2"


class DiamondFluorescence(str, enum.Enum):
    """Fluorescence intensity levels."""

    NONE = "none"
    FAINT = "faint"
    MEDIUM = "medium"
    STRONG = "strong"
    VERY_STRONG = "very_strong"


class LabName(str, enum.Enum):
    """Recognized gemological grading laboratories."""

    GIA = "GIA"
    IGI = "IGI"
    HRD = "HRD"
    GCAL = "GCAL"
    SGL = "SGL"
    AGS = "AGS"
    OTHER = "OTHER"


class DiamondListingStatus(str, enum.Enum):
    """Moderation and catalogue lifecycle status."""

    DRAFT = "draft"
    PENDING = "pending"
    PUBLISHED = "published"
    REJECTED = "rejected"
    UNAVAILABLE = "unavailable"


class DiamondMediaType(str, enum.Enum):
    """Supported diamond media asset types."""

    IMAGE = "image"
    VIDEO = "video"


class Diamond(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Diamond inventory item linked to an approved supplier profile."""

    __tablename__ = "diamonds"
    __table_args__ = (
        UniqueConstraint("supplier_profile_id", "sku", name="uq_diamond_supplier_sku"),
        CheckConstraint(
            "quantity_available >= 0",
            name="ck_diamond_quantity_available_non_neg",
        ),
        CheckConstraint(
            "quantity_reserved >= 0",
            name="ck_diamond_quantity_reserved_non_neg",
        ),
        CheckConstraint(
            "quantity_reserved <= quantity_available",
            name="ck_diamond_reserved_lte_available",
        ),
        Index(
            "ix_diamonds_catalogue_search",
            "listing_status",
            "is_available",
            "is_demo",
            "origin_type",
            "shape",
            "carat",
            "total_price",
        ),
        Index(
            "ix_diamonds_supplier_status",
            "supplier_profile_id",
            "listing_status",
        ),
    )

    supplier_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_profiles.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    origin_type: Mapped[DiamondOrigin] = mapped_column(
        Enum(
            DiamondOrigin,
            name="diamond_origin",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        index=True,
    )
    shape: Mapped[DiamondShape] = mapped_column(
        Enum(
            DiamondShape,
            name="diamond_shape",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        index=True,
    )
    carat: Mapped[Decimal] = mapped_column(Numeric(7, 3), nullable=False, index=True)
    color: Mapped[DiamondColor] = mapped_column(
        Enum(
            DiamondColor,
            name="diamond_color",
            native_enum=False,
            length=16,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        index=True,
    )
    clarity: Mapped[DiamondClarity] = mapped_column(
        Enum(
            DiamondClarity,
            name="diamond_clarity",
            native_enum=False,
            length=16,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        index=True,
    )
    cut: Mapped[DiamondGrade | None] = mapped_column(
        Enum(
            DiamondGrade,
            name="diamond_cut_grade",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=True,
        index=True,
    )
    polish: Mapped[DiamondGrade] = mapped_column(
        Enum(
            DiamondGrade,
            name="diamond_polish_grade",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    symmetry: Mapped[DiamondGrade] = mapped_column(
        Enum(
            DiamondGrade,
            name="diamond_symmetry_grade",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    fluorescence: Mapped[DiamondFluorescence] = mapped_column(
        Enum(
            DiamondFluorescence,
            name="diamond_fluorescence",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        index=True,
    )
    measurements_mm: Mapped[str | None] = mapped_column(String(64), nullable=True)
    table_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    depth_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)

    # Exact monetary storage using Decimal/Numeric (INR default, extensible currency)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    price_per_carat: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    total_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, index=True)
    quantity_available: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    quantity_reserved: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    listing_status: Mapped[DiamondListingStatus] = mapped_column(
        Enum(
            DiamondListingStatus,
            name="diamond_listing_status",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=DiamondListingStatus.DRAFT,
        index=True,
    )
    moderation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    moderated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    moderated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)

    supplier_profile: Mapped["SupplierProfile"] = relationship(back_populates="diamonds")
    certifications: Mapped[list["DiamondCertification"]] = relationship(
        back_populates="diamond",
        cascade="all, delete-orphan",
    )
    media: Mapped[list["DiamondMedia"]] = relationship(
        back_populates="diamond",
        order_by="DiamondMedia.sort_order",
        cascade="all, delete-orphan",
    )


class DiamondCertification(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Supports multiple gemological certificates per diamond."""

    __tablename__ = "diamond_certifications"
    __table_args__ = (
        UniqueConstraint(
            "lab_name",
            "certificate_number",
            name="uq_diamond_cert_lab_number",
        ),
    )

    diamond_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("diamonds.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    lab_name: Mapped[LabName] = mapped_column(
        Enum(
            LabName,
            name="lab_name",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        index=True,
    )
    certificate_number: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    issue_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    verification_url: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # Optional private certificate file stored in MinIO/S3
    certificate_storage_provider: Mapped[str | None] = mapped_column(String(16), nullable=True)
    certificate_bucket_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    certificate_storage_key: Mapped[str | None] = mapped_column(String(512), unique=True, nullable=True)
    certificate_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    certificate_mime_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    certificate_size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    certificate_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)

    diamond: Mapped["Diamond"] = relationship(back_populates="certifications")


class DiamondMedia(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Private image or video asset associated with a diamond listing."""

    __tablename__ = "diamond_media"

    diamond_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("diamonds.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    media_type: Mapped[DiamondMediaType] = mapped_column(
        Enum(
            DiamondMediaType,
            name="diamond_media_type",
            native_enum=False,
            length=16,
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
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    diamond: Mapped["Diamond"] = relationship(back_populates="media")
