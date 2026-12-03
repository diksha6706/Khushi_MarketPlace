"""Stage 5.2.2 PaymentAttempt, PaymentWebhookEvent, and PaymentRefund SQLAlchemy models."""

import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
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
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class PaymentAttemptStatus(str, enum.Enum):
    """Lifecycle states for an order payment initiation/capture attempt."""

    INITIATED = "initiated"
    PENDING_CUSTOMER_ACTION = "pending_customer_action"
    AUTHORIZED = "authorized"
    CAPTURED = "captured"
    CAPTURE_ANOMALY = "capture_anomaly"
    FAILED = "failed"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"
    CANCELLED = "cancelled"


class PaymentWebhookProcessingStatus(str, enum.Enum):
    """Durable processing outcome for a verified provider webhook event."""

    RECEIVED = "received"
    PROCESSED = "processed"
    IGNORED = "ignored"
    UNMATCHED = "unmatched"
    FAILED = "failed"


class PaymentRefundStatus(str, enum.Enum):
    """Durable refund intent and execution lifecycle for late/anomalous captures."""

    PENDING = "pending"
    PROCESSING = "processing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REQUIRES_MANUAL_INTERVENTION = "requires_manual_intervention"


class PaymentAttempt(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Tracks a single provider payment intent/attempt tied to an Order."""

    __tablename__ = "payment_attempts"
    __table_args__ = (
        UniqueConstraint(
            "order_id",
            "idempotency_key",
            name="uq_payment_attempt_order_idempotency",
        ),
        CheckConstraint("amount > 0", name="ck_payment_attempt_amount_pos"),
        CheckConstraint(
            "captured_amount IS NULL OR captured_amount > 0",
            name="ck_payment_attempt_captured_amount_pos",
        ),
        Index(
            "uq_payment_attempt_single_in_flight",
            "order_id",
            unique=True,
            postgresql_where=text(
                "status IN ('initiated', 'pending_customer_action', 'authorized')"
            ),
        ),
        Index(
            "uq_payment_attempt_provider_order",
            "provider",
            "provider_order_id",
            unique=True,
            postgresql_where=text("provider_order_id IS NOT NULL"),
        ),
        Index(
            "uq_payment_attempt_provider_payment",
            "provider",
            "provider_payment_id",
            unique=True,
            postgresql_where=text("provider_payment_id IS NOT NULL"),
        ),
        Index(
            "ix_payment_attempts_order_status",
            "order_id",
            "status",
        ),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    buyer_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    captured_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(14, 2), nullable=True
    )
    captured_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)

    status: Mapped[PaymentAttemptStatus] = mapped_column(
        Enum(
            PaymentAttemptStatus,
            name="payment_attempt_status",
            native_enum=False,
            length=32,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=PaymentAttemptStatus.INITIATED,
        index=True,
    )
    provider_order_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider_payment_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    client_action_payload: Mapped[dict] = mapped_column(
        JSONB, default=dict, nullable=False
    )
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    anomaly_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    initiated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    authorized_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    captured_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    failed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    order: Mapped["Order"] = relationship()
    buyer_user: Mapped["User"] = relationship()
    refunds: Mapped[list["PaymentRefund"]] = relationship(
        back_populates="payment_attempt",
        order_by="PaymentRefund.created_at.asc()",
    )


class PaymentWebhookEvent(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Durable deduplication and audit log for verified provider webhook deliveries."""

    __tablename__ = "payment_webhook_events"
    __table_args__ = (
        UniqueConstraint(
            "provider",
            "provider_event_id",
            name="uq_webhook_provider_event",
        ),
        Index(
            "ix_payment_webhook_events_provider_status",
            "provider",
            "processing_status",
        ),
    )

    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)

    payment_attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("payment_attempts.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )

    signature_verified: Mapped[bool] = mapped_column(Boolean, nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    sanitized_payload: Mapped[dict] = mapped_column(
        JSONB, default=dict, nullable=False
    )
    processing_status: Mapped[PaymentWebhookProcessingStatus] = mapped_column(
        Enum(
            PaymentWebhookProcessingStatus,
            name="payment_webhook_processing_status",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=PaymentWebhookProcessingStatus.RECEIVED,
        index=True,
    )
    processing_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class PaymentRefund(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Durable compensating refund intent for late or anomalous captures."""

    __tablename__ = "payment_refunds"
    __table_args__ = (
        UniqueConstraint(
            "payment_attempt_id",
            "reason",
            name="uq_refund_attempt_reason",
        ),
        CheckConstraint("amount > 0", name="ck_payment_refund_amount_pos"),
        CheckConstraint(
            "attempt_count >= 0", name="ck_payment_refund_attempt_count_non_neg"
        ),
        Index(
            "uq_payment_refund_provider_id",
            "provider",
            "provider_refund_id",
            unique=True,
            postgresql_where=text("provider_refund_id IS NOT NULL"),
        ),
        Index(
            "ix_payment_refunds_order_status",
            "order_id",
            "status",
        ),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    payment_attempt_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("payment_attempts.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)

    status: Mapped[PaymentRefundStatus] = mapped_column(
        Enum(
            PaymentRefundStatus,
            name="payment_refund_status",
            native_enum=False,
            length=32,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=PaymentRefundStatus.PENDING,
        index=True,
    )
    provider_refund_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_dispatched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    initiated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    order: Mapped["Order"] = relationship()
    payment_attempt: Mapped["PaymentAttempt"] = relationship(back_populates="refunds")
    initiated_by_user: Mapped["User | None"] = relationship()
