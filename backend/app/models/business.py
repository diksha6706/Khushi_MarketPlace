"""Business account, onboarding profile, and multi-user membership SQLAlchemy models."""

import enum
import uuid
from datetime import datetime
from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class BusinessType(str, enum.Enum):
    """Supported business entity types."""

    B2B_BUYER = "b2b_buyer"
    SUPPLIER = "supplier"


class OnboardingStatus(str, enum.Enum):
    """Lifecycle status of a business onboarding application."""

    DRAFT = "draft"
    SUBMITTED = "submitted"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    REJECTED = "rejected"


class BusinessMembershipRole(str, enum.Enum):
    """Role of a user inside a business account."""

    OWNER = "owner"
    MANAGER = "manager"
    BUYER = "buyer"


class MembershipStatus(str, enum.Enum):
    """Status of a user's membership in a business account."""

    ACTIVE = "active"
    SUSPENDED = "suspended"


class BusinessAccount(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Organization account supporting onboarding details and multiple users."""

    __tablename__ = "business_accounts"

    account_type: Mapped[BusinessType] = mapped_column(
        Enum(
            BusinessType,
            name="business_type",
            native_enum=False,
            length=32,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    trade_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    registration_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    tax_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    country: Mapped[str] = mapped_column(String(2), nullable=False, default="IN")
    default_currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    contact_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    website: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address_line1: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address_line2: Mapped[str | None] = mapped_column(String(255), nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    state: Mapped[str | None] = mapped_column(String(120), nullable=True)
    postal_code: Mapped[str | None] = mapped_column(String(32), nullable=True)

    onboarding_status: Mapped[OnboardingStatus] = mapped_column(
        Enum(
            OnboardingStatus,
            name="onboarding_status",
            native_enum=False,
            length=32,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=OnboardingStatus.DRAFT,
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
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    memberships: Mapped[list["BusinessMembership"]] = relationship(
        back_populates="business_account",
        cascade="all, delete-orphan",
    )
    documents: Mapped[list["Document"]] = relationship(
        back_populates="business_account",
        cascade="all, delete-orphan",
    )


class BusinessMembership(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Links users to business accounts with role-scoped permissions."""

    __tablename__ = "business_memberships"
    __table_args__ = (
        UniqueConstraint(
            "business_account_id",
            "user_id",
            name="uq_business_membership_account_user",
        ),
    )

    business_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("business_accounts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    member_role: Mapped[BusinessMembershipRole] = mapped_column(
        Enum(
            BusinessMembershipRole,
            name="business_membership_role",
            native_enum=False,
            length=32,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    status: Mapped[MembershipStatus] = mapped_column(
        Enum(
            MembershipStatus,
            name="membership_status",
            native_enum=False,
            length=32,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=MembershipStatus.ACTIVE,
    )
    added_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    business_account: Mapped["BusinessAccount"] = relationship(
        back_populates="memberships"
    )
    user: Mapped["User"] = relationship(
        back_populates="business_memberships",
        foreign_keys=[user_id],
    )
