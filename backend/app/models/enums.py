"""Reusable domain enums shared by SQLAlchemy models and Pydantic schemas."""

from enum import Enum


class StrEnum(str, Enum):
    """String-backed Enum with lowercase canonical values."""

    def __str__(self) -> str:
        return self.value


class UserRole(StrEnum):
    """Platform actor roles."""

    CUSTOMER = "customer"
    RESTAURANT = "restaurant"
    RIDER = "rider"
    ADMIN = "admin"


class AccountStatus(StrEnum):
    """User account lifecycle status."""

    ACTIVE = "active"
    INACTIVE = "inactive"
    SUSPENDED = "suspended"


class RestaurantOperatingStatus(StrEnum):
    """Operational availability of a restaurant."""

    OPEN = "open"
    CLOSED = "closed"
    PAUSED = "paused"


class VehicleType(StrEnum):
    """Delivery vehicle categories for riders."""

    BICYCLE = "bicycle"
    SCOOTER = "scooter"
    MOTORCYCLE = "motorcycle"
    CAR = "car"


class RiderAvailability(StrEnum):
    """Real-time rider availability state."""

    AVAILABLE = "available"
    BUSY = "busy"
    OFFLINE = "offline"


class OrderStatus(StrEnum):
    """Canonical order state machine values."""

    PENDING = "pending"
    CONFIRMED = "confirmed"
    PREPARING = "preparing"
    READY_FOR_PICKUP = "ready_for_pickup"
    ASSIGNED = "assigned"
    PICKED_UP = "picked_up"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class PaymentStatus(StrEnum):
    """Payment transaction lifecycle states."""

    PENDING = "pending"
    SUCCESSFUL = "successful"
    FAILED = "failed"
    REFUNDED = "refunded"


class DispatchOfferStatus(StrEnum):
    """Lifecycle states for a rider dispatch offer."""

    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class OutboxEventStatus(StrEnum):
    """Lifecycle states for transactional dispatch outbox events."""

    PENDING = "pending"
    PUBLISHED = "published"
    FAILED = "failed"


class ExternalOrderStatus(StrEnum):
    """Official external challenge order lifecycle statuses."""

    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    READY = "READY"
    PICKED_UP = "PICKED_UP"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class WebhookProcessingStatus(StrEnum):
    """Processing status for inbound provider webhook events."""

    PENDING = "pending"
    PROCESSED = "processed"
    FAILED = "failed"
    IGNORED = "ignored"


class ConversationStatus(StrEnum):
    """Support conversation status."""

    OPEN = "open"
    RESOLVED = "resolved"
    CLOSED = "closed"


class BatchStatus(StrEnum):
    """Lifecycle states for a multi-order delivery batch (Part 11)."""

    CREATED = "created"
    ASSIGNED = "assigned"
    PICKUP_IN_PROGRESS = "pickup_in_progress"
    IN_TRANSIT = "in_transit"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


def enum_values(enum_cls: type[Enum]) -> list[str]:
    """Return canonical enum values for SQLAlchemy Enum(values_callable=...)."""
    return [member.value for member in enum_cls]
