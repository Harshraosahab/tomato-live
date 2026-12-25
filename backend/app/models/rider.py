"""RiderProfile and RiderLocation ORM models."""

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
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.enums import RiderAvailability, VehicleType, enum_values
from app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.dispatch import DispatchOffer
    from app.models.order import Order
    from app.models.user import User


class RiderProfile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Operational profile and capacity state for a delivery rider."""

    __tablename__ = "rider_profiles"
    __table_args__ = (
        CheckConstraint("max_order_capacity >= 1", name="max_capacity_positive"),
        CheckConstraint(
            "current_active_order_count >= 0",
            name="active_orders_non_negative",
        ),
        CheckConstraint(
            "current_active_order_count <= max_order_capacity",
            name="active_orders_within_capacity",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )
    vehicle_type: Mapped[VehicleType] = mapped_column(
        SAEnum(
            VehicleType,
            name="vehicle_type_enum",
            values_callable=enum_values,
            native_enum=True,
        ),
        nullable=False,
    )
    availability_status: Mapped[RiderAvailability] = mapped_column(
        SAEnum(
            RiderAvailability,
            name="rider_availability_enum",
            values_callable=enum_values,
            native_enum=True,
        ),
        nullable=False,
        default=RiderAvailability.OFFLINE,
        server_default=RiderAvailability.OFFLINE.value,
        index=True,
    )
    max_order_capacity: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default="1",
    )
    current_active_order_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="rider_profile")
    assigned_orders: Mapped[list["Order"]] = relationship(
        "Order",
        back_populates="assigned_rider",
    )
    locations: Mapped[list["RiderLocation"]] = relationship(
        "RiderLocation",
        back_populates="rider",
        cascade="all, delete-orphan",
    )
    dispatch_offers: Mapped[list["DispatchOffer"]] = relationship(
        "DispatchOffer",
        back_populates="rider",
        cascade="all, delete-orphan",
    )


class RiderLocation(UUIDPrimaryKeyMixin, Base):
    """Historical GPS coordinate sample recorded for a rider."""

    __tablename__ = "rider_locations"
    __table_args__ = (
        CheckConstraint("latitude >= -90 AND latitude <= 90", name="latitude_range"),
        CheckConstraint(
            "longitude >= -180 AND longitude <= 180", name="longitude_range"
        ),
        Index("ix_rider_locations_rider_recorded_at", "rider_id", "recorded_at"),
    )

    rider_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("rider_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    latitude: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    longitude: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    # Relationships
    rider: Mapped["RiderProfile"] = relationship(
        "RiderProfile",
        back_populates="locations",
    )
