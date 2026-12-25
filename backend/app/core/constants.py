"""Application-wide constants."""

from decimal import Decimal

API_V1_PREFIX = "/api/v1"
SERVICE_DESCRIPTION = "Order Dispatch and Live Tracking Backend"
PART_STATUS = "Part 4 - Order Management, State Machine & Idempotency"
DEFAULT_DELIVERY_FEE = Decimal("40.00")

HTTP_STATUS_ERROR_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    429: "TOO_MANY_REQUESTS",
    500: "INTERNAL_SERVER_ERROR",
    503: "SERVICE_UNAVAILABLE",
}
