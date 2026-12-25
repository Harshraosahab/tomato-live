"""SQLAlchemy ORM models package.

Importing this package registers every business model with `Base.metadata`
so Alembic autogenerate discovers the complete schema.
"""

from app.database.base import Base
from app.models.batch import DispatchBatch, DispatchBatchOrder
from app.models.dispatch import DispatchOffer, DispatchOutboxEvent
from app.models.enums import (
    AccountStatus,
    BatchStatus,
    ConversationStatus,
    DispatchOfferStatus,
    ExternalOrderStatus,
    OrderStatus,
    OutboxEventStatus,
    PaymentStatus,
    RestaurantOperatingStatus,
    RiderAvailability,
    UserRole,
    VehicleType,
    WebhookProcessingStatus,
)
from app.models.idempotency import IdempotencyRecord
from app.models.order import Order, OrderItem, OrderStatusHistory
from app.models.payment import Payment
from app.models.restaurant import MenuItem, Restaurant
from app.models.rider import RiderLocation, RiderProfile
from app.models.support import SupportConversation, SupportMessage
from app.models.user import User
from app.models.webhook import WebhookEvent

__all__ = [
    "AccountStatus",
    "Base",
    "BatchStatus",
    "ConversationStatus",
    "DispatchBatch",
    "DispatchBatchOrder",
    "DispatchOffer",
    "DispatchOfferStatus",
    "DispatchOutboxEvent",
    "ExternalOrderStatus",
    "IdempotencyRecord",
    "MenuItem",
    "Order",
    "OrderItem",
    "OrderStatus",
    "OrderStatusHistory",
    "OutboxEventStatus",
    "Payment",
    "PaymentStatus",
    "Restaurant",
    "RestaurantOperatingStatus",
    "RiderAvailability",
    "RiderLocation",
    "RiderProfile",
    "SupportConversation",
    "SupportMessage",
    "User",
    "UserRole",
    "VehicleType",
    "WebhookEvent",
    "WebhookProcessingStatus",
]
