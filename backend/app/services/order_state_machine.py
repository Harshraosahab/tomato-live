"""Centralized order state machine and official external status mapping."""

from app.models.enums import ExternalOrderStatus, OrderStatus

# Official external challenge lifecycle mapping:
# PLACED -> ACCEPTED -> READY -> PICKED_UP -> DELIVERED (plus CANCELLED).
# Internal DB enum values are preserved for backwards compatibility with Parts 1-7.
INTERNAL_TO_EXTERNAL_STATUS: dict[OrderStatus, ExternalOrderStatus] = {
    OrderStatus.PENDING: ExternalOrderStatus.PLACED,
    OrderStatus.CONFIRMED: ExternalOrderStatus.ACCEPTED,
    OrderStatus.PREPARING: ExternalOrderStatus.ACCEPTED,
    OrderStatus.READY_FOR_PICKUP: ExternalOrderStatus.READY,
    # Assigned rider is heading to pickup; food is ready and not yet picked up.
    OrderStatus.ASSIGNED: ExternalOrderStatus.READY,
    OrderStatus.PICKED_UP: ExternalOrderStatus.PICKED_UP,
    OrderStatus.IN_TRANSIT: ExternalOrderStatus.PICKED_UP,
    OrderStatus.DELIVERED: ExternalOrderStatus.DELIVERED,
    OrderStatus.CANCELLED: ExternalOrderStatus.CANCELLED,
}


def to_external_status(status: OrderStatus) -> ExternalOrderStatus:
    """Map an internal OrderStatus enum value to the official external status."""
    return INTERNAL_TO_EXTERNAL_STATUS[status]


# Full conceptual transition graph for the OrderStatus enum.
# Restaurant/admin API exposes ONLY the preparation lifecycle transitions.
PART_4_ALLOWED_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.PENDING: frozenset({OrderStatus.CONFIRMED, OrderStatus.CANCELLED}),
    OrderStatus.CONFIRMED: frozenset({OrderStatus.PREPARING, OrderStatus.CANCELLED}),
    OrderStatus.PREPARING: frozenset(
        {OrderStatus.READY_FOR_PICKUP, OrderStatus.CANCELLED}
    ),
    OrderStatus.READY_FOR_PICKUP: frozenset({OrderStatus.CANCELLED}),
    OrderStatus.ASSIGNED: frozenset(),
    OrderStatus.PICKED_UP: frozenset(),
    OrderStatus.IN_TRANSIT: frozenset(),
    # Terminal states
    OrderStatus.DELIVERED: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
}

# Rider fulfillment transitions (strictly restricted to the assigned rider).
RIDER_ALLOWED_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.ASSIGNED: frozenset({OrderStatus.PICKED_UP}),
    OrderStatus.PICKED_UP: frozenset({OrderStatus.IN_TRANSIT, OrderStatus.DELIVERED}),
    OrderStatus.IN_TRANSIT: frozenset({OrderStatus.DELIVERED}),
}

RIDER_FULFILLMENT_STATUSES: frozenset[OrderStatus] = frozenset(
    {OrderStatus.PICKED_UP, OrderStatus.IN_TRANSIT, OrderStatus.DELIVERED}
)


def get_allowed_next_statuses(current_status: OrderStatus) -> list[OrderStatus]:
    """Return sorted list of valid next restaurant/admin statuses."""
    allowed = PART_4_ALLOWED_TRANSITIONS.get(current_status, frozenset())
    return sorted(allowed, key=lambda s: s.value)


def get_allowed_rider_next_statuses(current_status: OrderStatus) -> list[OrderStatus]:
    """Return sorted list of valid next rider fulfillment statuses."""
    allowed = RIDER_ALLOWED_TRANSITIONS.get(current_status, frozenset())
    return sorted(allowed, key=lambda s: s.value)


def can_transition(current_status: OrderStatus, target_status: OrderStatus) -> bool:
    """Return True if transitioning current_status -> target_status is allowed for restaurant/admin."""
    return target_status in PART_4_ALLOWED_TRANSITIONS.get(current_status, frozenset())


def can_rider_transition(current_status: OrderStatus, target_status: OrderStatus) -> bool:
    """Return True if transitioning current_status -> target_status is allowed for the assigned rider."""
    return target_status in RIDER_ALLOWED_TRANSITIONS.get(current_status, frozenset())
