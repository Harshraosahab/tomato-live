"""DispatchBatch and DispatchBatchOrder ORM models for Part 11 smart order batching."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.enums import BatchStatus, enum_values
from app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.order import Order
    from app.models.rider import RiderProfile


class DispatchBatch(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Group of compatible orders assigned together to a single rider."""

    __tablename__ = "dispatch_batches"
    __table_args__ = (
        CheckConstraint("max_capacity >= 2", name="max_capacity_at_least_two"),
        CheckConstraint("current_order_count >= 0", name="current_order_count_non_negative"),
        CheckConstraint(
            "current_order_count <= max_capacity",
            name="current_order_count_within_capacity",
        ),
        CheckConstraint(
            "total_route_distance_km >= 0",
            name="total_route_distance_non_negative",
        ),
        Index("ix_dispatch_batches_rider_status", "rider_id", "batch_status"),
    )

    rider_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("rider_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    batch_status: Mapped[BatchStatus] = mapped_column(
        SAEnum(
            BatchStatus,
            name="batch_status_enum",
            values_callable=enum_values,
            native_enum=True,
        ),
        nullable=False,
        default=BatchStatus.ASSIGNED,
        server_default=BatchStatus.ASSIGNED.value,
        index=True,
    )
    max_capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    current_order_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_route_distance_km: Mapped[Decimal] = mapped_column(
        Numeric(10, 3),
        nullable=False,
        default=Decimal("0.000"),
    )
    estimated_completion_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    estimated_completion_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Relationships
    rider: Mapped["RiderProfile"] = relationship("RiderProfile")
    batch_orders: Mapped[list["DispatchBatchOrder"]] = relationship(
        "DispatchBatchOrder",
        back_populates="batch",
        cascade="all, delete-orphan",
        order_by="DispatchBatchOrder.stop_sequence.asc()",
    )


class DispatchBatchOrder(UUIDPrimaryKeyMixin, Base):
    """Order membership and validated pickup->delivery stop ordering inside a DispatchBatch."""

    __tablename__ = "dispatch_batch_orders"
    __table_args__ = (
        UniqueConstraint("batch_id", "order_id", name="uq_dispatch_batch_orders_batch_order"),
        UniqueConstraint(
            "batch_id",
            "stop_sequence",
            name="uq_dispatch_batch_orders_batch_stop_seq",
        ),
        CheckConstraint("stop_sequence >= 1", name="stop_sequence_positive"),
        CheckConstraint("pickup_sequence >= 1", name="pickup_sequence_positive"),
        CheckConstraint(
            "delivery_sequence > pickup_sequence",
            name="delivery_after_pickup",
        ),
        Index(
            "uq_dispatch_batch_orders_one_active_per_order",
            "order_id",
            unique=True,
            postgresql_where=text("is_active = true"),
            sqlite_where=text("is_active = true"),
        ),
        Index("ix_dispatch_batch_orders_batch_active", "batch_id", "is_active"),
    )

    batch_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("dispatch_batches.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    stop_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    pickup_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    delivery_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
        index=True,
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )
    picked_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    batch: Mapped["DispatchBatch"] = relationship("DispatchBatch", back_populates="batch_orders")
    order: Mapped["Order"] = relationship("Order")
