"""SupportConversation and SupportMessage ORM models."""

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, Boolean, Enum as SAEnum, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.enums import ConversationStatus, enum_values
from app.models.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.order import Order
    from app.models.user import User


class SupportConversation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Customer support conversation optionally linked to an order."""

    __tablename__ = "support_conversations"
    __table_args__ = (
        Index(
            "ix_support_conversations_customer_status",
            "customer_user_id",
            "conversation_status",
        ),
    )

    customer_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("orders.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    conversation_status: Mapped[ConversationStatus] = mapped_column(
        SAEnum(
            ConversationStatus,
            name="conversation_status_enum",
            values_callable=enum_values,
            native_enum=True,
        ),
        nullable=False,
        default=ConversationStatus.OPEN,
        server_default=ConversationStatus.OPEN.value,
        index=True,
    )

    # Relationships
    customer: Mapped["User"] = relationship(
        "User",
        back_populates="support_conversations",
    )
    order: Mapped["Order | None"] = relationship(
        "Order",
        back_populates="support_conversations",
    )
    messages: Mapped[list["SupportMessage"]] = relationship(
        "SupportMessage",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="SupportMessage.created_at.asc()",
    )


class SupportMessage(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Persisted turn in a SupportConversation (no secrets, prompts, or private PII)."""

    __tablename__ = "support_messages"
    __table_args__ = (
        Index(
            "ix_support_messages_conv_created",
            "conversation_id",
            "created_at",
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("support_conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sender_role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("orders.id", ondelete="SET NULL"),
        nullable=True,
    )
    delay_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tools_used: Mapped[list[str]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    grounded_in_order_data: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    provider: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default="deterministic_fallback",
        server_default="deterministic_fallback",
    )

    # Relationships
    conversation: Mapped["SupportConversation"] = relationship(
        "SupportConversation",
        back_populates="messages",
    )
