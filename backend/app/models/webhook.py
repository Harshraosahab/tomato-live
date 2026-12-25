"""WebhookEvent ORM model."""

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Enum as SAEnum, JSON, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.enums import WebhookProcessingStatus, enum_values
from app.models.mixins import CreatedAtMixin, UUIDPrimaryKeyMixin, utc_now


class WebhookEvent(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Inbound provider webhook event persisted for idempotent processing."""

    __tablename__ = "webhook_events"
    __table_args__ = (
        CheckConstraint(
            "processed_at IS NULL OR processed_at >= created_at",
            name="processed_after_created",
        ),
    )

    provider_event_id: Mapped[str] = mapped_column(
        String(160),
        unique=True,
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    processing_status: Mapped[WebhookProcessingStatus] = mapped_column(
        SAEnum(
            WebhookProcessingStatus,
            name="webhook_processing_status_enum",
            values_callable=enum_values,
            native_enum=True,
        ),
        nullable=False,
        default=WebhookProcessingStatus.PENDING,
        server_default=WebhookProcessingStatus.PENDING.value,
        index=True,
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
        index=True,
    )
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
