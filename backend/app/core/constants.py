"""Application-wide constants."""

from decimal import Decimal

API_V1_PREFIX = "/api/v1"
SERVICE_DESCRIPTION = "Order Dispatch and Live Tracking Backend"
PART_STATUS = "operational"
DEFAULT_DELIVERY_FEE = Decimal("40.00")

# Dedicated demo account identifiers used for read-only scoping (never secrets).
DEMO_EMAIL_DOMAIN = "tomatolive.dev"
DEMO_CUSTOMER_EMAIL = f"customer.demo@{DEMO_EMAIL_DOMAIN}"
READ_ONLY_DEMO_ADMIN_EMAIL = f"admin.demo@{DEMO_EMAIL_DOMAIN}"
DEMO_ORDER_KEY_PREFIX = "demo-order-"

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
