"""Centralized order state machine built on the existing OrderStatus enum."""

from app.models.enums import OrderStatus

# Full conceptual transition graph for the OrderStatus enum.
# Part 4 exposes ONLY the restaurant/admin preparation lifecycle transitions.
PART_4_ALLOWED_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.PENDING: frozenset({OrderStatus.CONFIRMED, OrderStatus.CANCELLED}),
    OrderStatus.CONFIRMED: frozenset({OrderStatus.PREPARING, OrderStatus.CANCELLED}),
    OrderStatus.PREPARING: frozenset(
        {OrderStatus.READY_FOR_PICKUP, OrderStatus.CANCELLED}
    ),
    # Reserved for future dispatch/rider modules (no transitions allowed via Part 4 API).
    OrderStatus.READY_FOR_PICKUP: frozenset(),
    OrderStatus.ASSIGNED: frozenset(),
    OrderStatus.PICKED_UP: frozenset(),
    OrderStatus.IN_TRANSIT: frozenset(),
    # Terminal states
    OrderStatus.DELIVERED: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
}


def get_allowed_next_statuses(current_status: OrderStatus) -> list[OrderStatus]:
    """Return sorted list of valid next statuses permitted in Part 4."""
    allowed = PART_4_ALLOWED_TRANSITIONS.get(current_status, frozenset())
    return sorted(allowed, key=lambda s: s.value)


def can_transition(current_status: OrderStatus, target_status: OrderStatus) -> bool:
    """Return True if transitioning current_status -> target_status is allowed in Part 4."""
    return target_status in PART_4_ALLOWED_TRANSITIONS.get(current_status, frozenset())
