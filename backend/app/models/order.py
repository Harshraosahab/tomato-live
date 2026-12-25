"""Order, OrderItem, and OrderStatusHistory ORM models."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.enums import OrderStatus, enum_values
from app.models.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.dispatch import DispatchOffer
    from app.models.payment import Payment
    from app.models.restaurant import MenuItem, Restaurant
    from app.models.rider import RiderProfile
    from app.models.support import SupportConversation
    from app.models.user import User


class Order(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Customer food order and delivery snapshot."""

    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint(
            "customer_user_id",
            "idempotency_key",
            name="uq_orders_customer_user_id_idempotency_key",
        ),
        CheckConstraint("subtotal >= 0", name="subtotal_non_negative"),
        CheckConstraint("delivery_fee >= 0", name="delivery_fee_non_negative"),
        CheckConstraint("total >= 0", name="total_non_negative"),
        CheckConstraint("total = subtotal + delivery_fee", name="total_matches_sum"),
        CheckConstraint(
            "delivery_latitude >= -90 AND delivery_latitude <= 90",
            name="delivery_latitude_range",
        ),
        CheckConstraint(
            "delivery_longitude >= -180 AND delivery_longitude <= 180",
            name="delivery_longitude_range",
        ),
        Index("ix_orders_status_created_at", "order_status", "created_at"),
        Index("ix_orders_restaurant_status", "restaurant_id", "order_status"),
        Index("ix_orders_customer_created_at", "customer_user_id", "created_at"),
    )

    customer_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    restaurant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("restaurants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    assigned_rider_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("rider_profiles.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    order_status: Mapped[OrderStatus] = mapped_column(
        SAEnum(
            OrderStatus,
            name="order_status_enum",
            values_callable=enum_values,
            native_enum=True,
        ),
        nullable=False,
        default=OrderStatus.PENDING,
        server_default=OrderStatus.PENDING.value,
        index=True,
    )
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    delivery_fee: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default="0.00",
    )
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    delivery_address: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_latitude: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    delivery_longitude: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)

    # Relationships
    customer: Mapped["User"] = relationship(
        "User",
        back_populates="orders",
        foreign_keys=[customer_user_id],
    )
    restaurant: Mapped["Restaurant"] = relationship(
        "Restaurant",
        back_populates="orders",
    )
    assigned_rider: Mapped["RiderProfile | None"] = relationship(
        "RiderProfile",
        back_populates="assigned_orders",
    )
    items: Mapped[list["OrderItem"]] = relationship(
        "OrderItem",
        back_populates="order",
        cascade="all, delete-orphan",
    )
    payments: Mapped[list["Payment"]] = relationship(
        "Payment",
        back_populates="order",
    )
    status_history: Mapped[list["OrderStatusHistory"]] = relationship(
        "OrderStatusHistory",
        back_populates="order",
        cascade="all, delete-orphan",
        order_by="OrderStatusHistory.created_at",
    )
    dispatch_offers: Mapped[list["DispatchOffer"]] = relationship(
        "DispatchOffer",
        back_populates="order",
        cascade="all, delete-orphan",
    )
    support_conversations: Mapped[list["SupportConversation"]] = relationship(
        "SupportConversation",
        back_populates="order",
    )


class OrderItem(UUIDPrimaryKeyMixin, Base):
    """Line item captured on an order with point-in-time unit pricing."""

    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price > 0", name="unit_price_positive"),
        CheckConstraint("item_subtotal > 0", name="item_subtotal_positive"),
        CheckConstraint(
            "item_subtotal = unit_price * quantity",
            name="item_subtotal_matches_product",
        ),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    menu_item_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("menu_items.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    item_subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    # Relationships
    order: Mapped["Order"] = relationship("Order", back_populates="items")
    menu_item: Mapped["MenuItem"] = relationship(
        "MenuItem",
        back_populates="order_items",
    )


class OrderStatusHistory(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Immutable audit log of order status transitions."""

    __tablename__ = "order_status_history"
    __table_args__ = (
        Index("ix_order_status_history_order_created_at", "order_id", "created_at"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    previous_status: Mapped[OrderStatus | None] = mapped_column(
        SAEnum(
            OrderStatus,
            name="order_status_enum",
            values_callable=enum_values,
            native_enum=True,
        ),
        nullable=True,
    )
    new_status: Mapped[OrderStatus] = mapped_column(
        SAEnum(
            OrderStatus,
            name="order_status_enum",
            values_callable=enum_values,
            native_enum=True,
        ),
        nullable=False,
        index=True,
    )
    changed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    # Relationships
    order: Mapped["Order"] = relationship("Order", back_populates="status_history")
    changed_by: Mapped["User | None"] = relationship(
        "User",
        back_populates="order_status_changes",
    )
