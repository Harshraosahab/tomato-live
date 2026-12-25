"""User account ORM model."""

from typing import TYPE_CHECKING

from sqlalchemy import Enum as SAEnum
from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.enums import AccountStatus, UserRole, enum_values
from app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.idempotency import IdempotencyRecord
    from app.models.order import Order, OrderStatusHistory
    from app.models.restaurant import Restaurant
    from app.models.rider import RiderProfile
    from app.models.support import SupportConversation


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Platform user across customer, restaurant, rider, and admin roles."""

    __tablename__ = "users"

    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        index=True,
        nullable=False,
    )
    phone_number: Mapped[str] = mapped_column(String(20), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        SAEnum(
            UserRole,
            name="user_role_enum",
            values_callable=enum_values,
            native_enum=True,
        ),
        nullable=False,
        index=True,
    )
    account_status: Mapped[AccountStatus] = mapped_column(
        SAEnum(
            AccountStatus,
            name="account_status_enum",
            values_callable=enum_values,
            native_enum=True,
        ),
        nullable=False,
        default=AccountStatus.ACTIVE,
        server_default=AccountStatus.ACTIVE.value,
        index=True,
    )

    # Relationships
    restaurants: Mapped[list["Restaurant"]] = relationship(
        "Restaurant",
        back_populates="owner",
    )
    rider_profile: Mapped["RiderProfile | None"] = relationship(
        "RiderProfile",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )
    orders: Mapped[list["Order"]] = relationship(
        "Order",
        back_populates="customer",
        foreign_keys="Order.customer_user_id",
    )
    order_status_changes: Mapped[list["OrderStatusHistory"]] = relationship(
        "OrderStatusHistory",
        back_populates="changed_by",
    )
    idempotency_records: Mapped[list["IdempotencyRecord"]] = relationship(
        "IdempotencyRecord",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    support_conversations: Mapped[list["SupportConversation"]] = relationship(
        "SupportConversation",
        back_populates="customer",
    )
