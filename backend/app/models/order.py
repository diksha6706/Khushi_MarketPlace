"""Stage 5.2.1 Order, Supplier Sub-Order, Order Item, and Inventory Reservation models."""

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
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class OrderStatus(str, enum.Enum):
    """Parent buyer order lifecycle status."""

    PENDING_PAYMENT = "pending_payment"
    CONFIRMED = "confirmed"
    PARTIALLY_FULFILLED = "partially_fulfilled"
    FULFILLED = "fulfilled"
    COMPLETED = "completed"
    PARTIALLY_CANCELLED = "partially_cancelled"
    CANCELLED = "cancelled"
    REQUIRES_REFUND = "requires_refund"


class OrderPaymentStatus(str, enum.Enum):
    """Payment lifecycle status decoupled from fulfilment and parent order status."""

    UNPAID = "unpaid"
    PAYMENT_PENDING = "payment_pending"
    AUTHORIZED = "authorized"
    CAPTURED = "captured"
    CAPTURED_LATE_PENDING_REFUND = "captured_late_pending_refund"
    FAILED = "failed"
    EXPIRED = "expired"
    CAPTURE_MISMATCH = "capture_mismatch"
    REFUND_PENDING = "refund_pending"
    PARTIALLY_REFUNDED = "partially_refunded"
    REFUNDED = "refunded"


class SupplierFulfilmentStatus(str, enum.Enum):
    """Supplier sub-order fulfilment lifecycle status."""

    PENDING_PAYMENT = "pending_payment"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    CONFIRMED = "confirmed"
    PACKED = "packed"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    DISPUTED = "disputed"
    REFUND_APPROVED = "refund_approved"
    REFUNDED = "refunded"


class OrderItemSourceType(str, enum.Enum):
    """Whether an order line item came from direct catalogue pricing or an accepted quote."""

    CATALOGUE = "catalogue"
    QUOTATION = "quotation"


class ReservationStatus(str, enum.Enum):
    """Lifecycle status of a timed inventory hold."""

    ACTIVE = "active"
    CONSUMED = "consumed"
    RELEASED = "released"
    EXPIRED = "expired"


class Order(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Parent buyer order grouping one or more supplier sub-orders."""

    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint(
            "buyer_user_id",
            "idempotency_key",
            name="uq_order_buyer_idempotency_key",
        ),
        CheckConstraint("subtotal_amount > 0", name="ck_order_subtotal_pos"),
        CheckConstraint("tax_amount >= 0", name="ck_order_tax_non_neg"),
        CheckConstraint("total_amount > 0", name="ck_order_total_pos"),
        CheckConstraint(
            "subtotal_amount + tax_amount = total_amount",
            name="ck_order_total_balance",
        ),
        Index(
            "ix_orders_buyer_user_status",
            "buyer_user_id",
            "order_status",
        ),
        Index(
            "ix_orders_buyer_business_status",
            "buyer_business_id",
            "order_status",
        ),
        Index(
            "ix_orders_pending_expiry",
            "reservation_expires_at",
            postgresql_where=text("order_status = 'pending_payment'"),
        ),
    )

    order_number: Mapped[str] = mapped_column(
        String(32), unique=True, index=True, nullable=False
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
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    subtotal_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    # Unresolved Tax/GST policy: strictly 0.00 placeholder until tax rules are approved.
    tax_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00")
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)

    order_status: Mapped[OrderStatus] = mapped_column(
        Enum(
            OrderStatus,
            name="order_status",
            native_enum=False,
            length=32,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=OrderStatus.PENDING_PAYMENT,
        index=True,
    )
    payment_status: Mapped[OrderPaymentStatus] = mapped_column(
        Enum(
            OrderPaymentStatus,
            name="order_payment_status",
            native_enum=False,
            length=40,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=OrderPaymentStatus.UNPAID,
        index=True,
    )

    shipping_snapshot: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    reservation_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancelled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    buyer_user: Mapped["User"] = relationship(foreign_keys=[buyer_user_id])
    buyer_business: Mapped["BusinessAccount | None"] = relationship()
    supplier_orders: Mapped[list["SupplierOrder"]] = relationship(
        back_populates="order",
        order_by="SupplierOrder.created_at.asc()",
        cascade="all, delete-orphan",
    )
    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order",
        order_by="OrderItem.created_at.asc()",
        cascade="all, delete-orphan",
    )
    reservations: Mapped[list["InventoryReservation"]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",
    )


class SupplierOrder(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Supplier-scoped fulfilment sub-order under a parent Order."""

    __tablename__ = "supplier_orders"
    __table_args__ = (
        UniqueConstraint(
            "order_id",
            "supplier_profile_id",
            name="uq_supplier_order_parent_supplier",
        ),
        CheckConstraint("gross_amount > 0", name="ck_supplier_order_gross_pos"),
        CheckConstraint(
            "commission_rate >= 0 AND commission_rate < 1",
            name="ck_supplier_order_commission_rate_range",
        ),
        CheckConstraint(
            "commission_amount >= 0", name="ck_supplier_order_commission_non_neg"
        ),
        CheckConstraint(
            "supplier_net_amount >= 0", name="ck_supplier_order_net_non_neg"
        ),
        CheckConstraint(
            "commission_amount + supplier_net_amount = gross_amount",
            name="ck_supplier_order_commission_balance",
        ),
        Index(
            "ix_supplier_orders_supplier_status",
            "supplier_profile_id",
            "fulfilment_status",
        ),
    )

    sub_order_number: Mapped[str] = mapped_column(
        String(36), unique=True, index=True, nullable=False
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    supplier_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_profiles.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    fulfilment_status: Mapped[SupplierFulfilmentStatus] = mapped_column(
        Enum(
            SupplierFulfilmentStatus,
            name="supplier_fulfilment_status",
            native_enum=False,
            length=32,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=SupplierFulfilmentStatus.PENDING_PAYMENT,
        index=True,
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    gross_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    commission_rate: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    commission_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    supplier_net_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)

    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    tracking_number: Mapped[str | None] = mapped_column(String(128), nullable=True)
    carrier_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    fulfilment_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    packed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    shipped_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    order: Mapped["Order"] = relationship(back_populates="supplier_orders")
    supplier_profile: Mapped["SupplierProfile"] = relationship()
    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="supplier_order",
        order_by="OrderItem.created_at.asc()",
    )


class OrderItem(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Immutable line-item snapshot belonging to an Order and SupplierOrder."""

    __tablename__ = "order_items"
    __table_args__ = (
        UniqueConstraint(
            "order_id",
            "diamond_id",
            name="uq_order_item_order_diamond",
        ),
        Index(
            "uq_order_item_quotation_once",
            "quotation_id",
            unique=True,
            postgresql_where=text("quotation_id IS NOT NULL"),
        ),
        CheckConstraint(
            "(source_type = 'catalogue' AND enquiry_id IS NULL AND quotation_id IS NULL) "
            "OR (source_type = 'quotation' AND enquiry_id IS NOT NULL AND quotation_id IS NOT NULL)",
            name="ck_order_item_source_consistency",
        ),
        CheckConstraint("quantity >= 1", name="ck_order_item_qty_pos"),
        CheckConstraint("unit_price_per_carat > 0", name="ck_order_item_ppc_pos"),
        CheckConstraint("unit_total_price > 0", name="ck_order_item_unit_total_pos"),
        CheckConstraint("line_total > 0", name="ck_order_item_line_total_pos"),
        CheckConstraint(
            "commission_rate IS NULL OR (commission_rate >= 0 AND commission_rate < 1)",
            name="ck_order_item_commission_rate_range",
        ),
        CheckConstraint(
            "(commission_amount IS NULL AND supplier_net_amount IS NULL) "
            "OR (commission_amount >= 0 AND supplier_net_amount >= 0 AND commission_amount + supplier_net_amount = line_total)",
            name="ck_order_item_commission_balance",
        ),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    supplier_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_orders.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    diamond_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("diamonds.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    source_type: Mapped[OrderItemSourceType] = mapped_column(
        Enum(
            OrderItemSourceType,
            name="order_item_source_type",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    enquiry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("diamond_enquiries.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    quotation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("diamond_quotations.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )

    sku_snapshot: Mapped[str] = mapped_column(String(64), nullable=False)
    title_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    origin_type_snapshot: Mapped[str] = mapped_column(String(24), nullable=False)
    shape_snapshot: Mapped[str] = mapped_column(String(24), nullable=False)
    carat_snapshot: Mapped[Decimal] = mapped_column(Numeric(7, 3), nullable=False)
    color_snapshot: Mapped[str] = mapped_column(String(16), nullable=False)
    clarity_snapshot: Mapped[str] = mapped_column(String(16), nullable=False)

    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    unit_price_per_carat: Mapped[Decimal] = mapped_column(
        Numeric(14, 4), nullable=False
    )
    unit_total_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    commission_rate: Mapped[Decimal | None] = mapped_column(
        Numeric(6, 4), nullable=True
    )
    commission_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(14, 2), nullable=True
    )
    supplier_net_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(14, 2), nullable=True
    )

    order: Mapped["Order"] = relationship(back_populates="items")
    supplier_order: Mapped["SupplierOrder"] = relationship(back_populates="items")
    diamond: Mapped["Diamond"] = relationship()
    reservation: Mapped["InventoryReservation | None"] = relationship(
        back_populates="order_item",
        uselist=False,
    )


class InventoryReservation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Time-bounded inventory hold preventing overselling during unpaid checkout."""

    __tablename__ = "inventory_reservations"
    __table_args__ = (
        CheckConstraint("quantity >= 1", name="ck_reservation_qty_pos"),
        Index(
            "ix_inventory_reservations_active_exp",
            "expires_at",
            postgresql_where=text("status = 'active'"),
        ),
        Index(
            "ix_inventory_reservations_diamond_status",
            "diamond_id",
            "status",
        ),
    )

    diamond_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("diamonds.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    order_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("order_items.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[ReservationStatus] = mapped_column(
        Enum(
            ReservationStatus,
            name="reservation_status",
            native_enum=False,
            length=24,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=ReservationStatus.ACTIVE,
        index=True,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    released_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    order: Mapped["Order"] = relationship(back_populates="reservations")
    order_item: Mapped["OrderItem"] = relationship(back_populates="reservation")
    diamond: Mapped["Diamond"] = relationship()
