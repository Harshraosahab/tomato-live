"""SupportConversation ORM model."""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Enum as SAEnum, ForeignKey, Index, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.enums import ConversationStatus, enum_values
from app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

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
