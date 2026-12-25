"""DispatchOffer ORM model."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.enums import DispatchOfferStatus, enum_values
from app.models.mixins import CreatedAtMixin, UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.order import Order
    from app.models.rider import RiderProfile


class DispatchOffer(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Time-bounded delivery assignment offer extended to a rider."""

    __tablename__ = "dispatch_offers"
    __table_args__ = (
        CheckConstraint(
            "accepted_at IS NULL OR accepted_at >= created_at",
            name="accepted_after_created",
        ),
        Index("ix_dispatch_offers_order_status", "order_id", "offer_status"),
        Index("ix_dispatch_offers_rider_status", "rider_id", "offer_status"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    rider_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("rider_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    offer_status: Mapped[DispatchOfferStatus] = mapped_column(
        SAEnum(
            DispatchOfferStatus,
            name="dispatch_offer_status_enum",
            values_callable=enum_values,
            native_enum=True,
        ),
        nullable=False,
        default=DispatchOfferStatus.PENDING,
        server_default=DispatchOfferStatus.PENDING.value,
        index=True,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )
    accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    # Relationships
    order: Mapped["Order"] = relationship("Order", back_populates="dispatch_offers")
    rider: Mapped["RiderProfile"] = relationship(
        "RiderProfile",
        back_populates="dispatch_offers",
    )
