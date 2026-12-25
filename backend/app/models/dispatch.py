"""DispatchOffer and DispatchOutboxEvent ORM models."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.enums import DispatchOfferStatus, OutboxEventStatus, enum_values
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
        Index(
            "uq_dispatch_offers_one_pending_per_order",
            "order_id",
            unique=True,
            postgresql_where=text("offer_status = 'pending'"),
            sqlite_where=text("offer_status = 'pending'"),
        ),
        Index(
            "uq_dispatch_offers_one_accepted_per_order",
            "order_id",
            unique=True,
            postgresql_where=text("offer_status = 'accepted'"),
            sqlite_where=text("offer_status = 'accepted'"),
        ),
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


class DispatchOutboxEvent(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Transactional outbox record ensuring reliable at-least-once Redis dispatch publishing."""

    __tablename__ = "dispatch_outbox_events"
    __table_args__ = (
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        Index(
            "ix_dispatch_outbox_status_next_retry",
            "status",
            "next_retry_at",
            "created_at",
        ),
        Index(
            "ix_dispatch_outbox_aggregate",
            "aggregate_type",
            "aggregate_id",
        ),
    )

    event_id: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
    )
    aggregate_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="order",
        server_default="order",
    )
    aggregate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        index=True,
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(astext_type=Text()), "postgresql"),
        nullable=False,
    )
    status: Mapped[OutboxEventStatus] = mapped_column(
        SAEnum(
            OutboxEventStatus,
            name="outbox_event_status_enum",
            values_callable=enum_values,
            native_enum=True,
        ),
        nullable=False,
        default=OutboxEventStatus.PENDING,
        server_default=OutboxEventStatus.PENDING.value,
        index=True,
    )
    attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )
    published_at: Mapped[datetime | None] = mapped_column(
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
