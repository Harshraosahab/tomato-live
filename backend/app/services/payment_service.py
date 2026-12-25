"""Payment initiation, HMAC-SHA256 webhook verification, and idempotent processing."""

import hashlib
import hmac
import json
import re
import time
import uuid
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.config.settings import Settings
from app.core.exceptions import (
    AppException,
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
)
from app.core.logging import get_logger
from app.models.enums import (
    OrderStatus,
    PaymentStatus,
    UserRole,
    WebhookProcessingStatus,
)
from app.models.mixins import utc_now
from app.models.order import Order
from app.models.payment import Payment
from app.models.user import User
from app.models.webhook import WebhookEvent
from app.schemas.payment import (
    OrderPaymentsResponse,
    PaymentDetailResponse,
    PaymentWebhookPayload,
    WebhookProcessResponse,
)

logger = get_logger(__name__)

TWO_PLACES = Decimal("0.01")
_HEX_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
SANDBOX_PROVIDER_NAME = "sandbox"


def _round_money(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def compute_effective_payment_status(payments: list[Payment]) -> PaymentStatus:
    """Derive an order's authoritative payment status from persisted Payment rows."""
    if not payments:
        return PaymentStatus.PENDING
    if any(p.payment_status == PaymentStatus.SUCCESSFUL for p in payments):
        return PaymentStatus.SUCCESSFUL
    if any(p.payment_status == PaymentStatus.REFUNDED for p in payments):
        return PaymentStatus.REFUNDED
    # Order by newest first if timestamps are present
    latest = max(payments, key=lambda p: (p.updated_at or p.created_at))
    return latest.payment_status


def _to_payment_detail(
    payment: Payment,
    *,
    message: str | None = None,
) -> PaymentDetailResponse:
    return PaymentDetailResponse(
        id=payment.id,
        order_id=payment.order_id,
        payment_provider=payment.payment_provider,
        provider_transaction_id=payment.provider_transaction_id,
        amount=_round_money(payment.amount),
        payment_status=payment.payment_status,
        is_sandbox=payment.payment_provider.startswith("sandbox"),
        message=message,
        created_at=payment.created_at,
        updated_at=payment.updated_at,
    )


def sign_webhook_payload(raw_body: bytes, secret: str, timestamp: int | None = None) -> str:
    """Build an official `X-Signature: t=<unix>,v1=<hex>` header value."""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    signed_bytes = f"{ts}.".encode("utf-8") + raw_body
    digest = hmac.new(secret.encode("utf-8"), signed_bytes, hashlib.sha256).hexdigest()
    return f"t={ts},v1={digest}"


def parse_and_verify_webhook_signature(
    *,
    raw_body: bytes,
    signature_header: str | None,
    settings: Settings,
    now_unix: int | None = None,
) -> int:
    """Verify `X-Signature: t=<unix>,v1=<hex>` against HMAC-SHA256(secret, "<t>.<raw_body>").

    Returns the verified Unix timestamp on success.
    """
    secret = settings.payment_webhook_secret
    if not secret:
        raise AppException(
            message="Payment webhook secret is not configured.",
            code="SERVICE_UNAVAILABLE",
            status_code=503,
        )

    if not signature_header or not signature_header.strip():
        raise UnauthorizedError("Missing X-Signature header.")

    parts: dict[str, str] = {}
    for segment in signature_header.split(","):
        segment = segment.strip()
        if "=" not in segment:
            raise UnauthorizedError("Malformed X-Signature header.")
        key, value = segment.split("=", 1)
        parts[key.strip()] = value.strip()

    raw_ts = parts.get("t")
    provided_sig = parts.get("v1")
    if not raw_ts or not provided_sig:
        raise UnauthorizedError("X-Signature header must include both t and v1 values.")

    if not raw_ts.isdigit():
        raise UnauthorizedError("Webhook timestamp t must be a Unix epoch integer.")

    timestamp = int(raw_ts)
    current_unix = int(time.time()) if now_unix is None else int(now_unix)
    if abs(current_unix - timestamp) > settings.webhook_timestamp_tolerance_seconds:
        raise UnauthorizedError("Webhook signature timestamp has expired or is out of range.")

    if not _HEX_SHA256_RE.match(provided_sig):
        raise UnauthorizedError("Webhook signature v1 must be a valid SHA-256 hex digest.")

    signed_bytes = f"{timestamp}.".encode("utf-8") + raw_body
    expected_sig = hmac.new(
        secret.encode("utf-8"),
        signed_bytes,
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected_sig, provided_sig.lower()):
        raise UnauthorizedError("Invalid webhook signature.")

    return timestamp


def initiate_payment(
    db: Session,
    *,
    customer: User,
    order_id: uuid.UUID,
) -> tuple[PaymentDetailResponse, bool]:
    """Initiate a sandbox payment for an eligible order owned by the authenticated customer.

    Returns (PaymentDetailResponse, reused_existing_pending).
    """
    stmt = select(Order).where(Order.id == order_id)
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()

    order = db.scalar(stmt)
    if order is None or order.customer_user_id != customer.id:
        raise NotFoundError("Order not found.")

    if order.order_status == OrderStatus.CANCELLED:
        raise ConflictError("Cannot initiate payment for a cancelled order.")

    existing_payments = db.scalars(
        select(Payment)
        .where(Payment.order_id == order.id)
        .order_by(Payment.created_at.desc())
    ).all()

    if any(p.payment_status == PaymentStatus.SUCCESSFUL for p in existing_payments):
        raise ConflictError("This order has already been paid.")

    # Reuse an active pending payment instead of creating duplicates on double-clicks.
    pending = next(
        (p for p in existing_payments if p.payment_status == PaymentStatus.PENDING),
        None,
    )
    if pending is not None:
        return (
            _to_payment_detail(
                pending,
                message="Existing pending sandbox payment returned. No real charge was made.",
            ),
            True,
        )

    now = utc_now()
    payment = Payment(
        order_id=order.id,
        payment_provider=SANDBOX_PROVIDER_NAME,
        provider_transaction_id=None,
        amount=_round_money(order.total),
        payment_status=PaymentStatus.PENDING,
        created_at=now,
        updated_at=now,
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)

    logger.info(
        "Sandbox payment initiated",
        extra={
            "payment_id": str(payment.id),
            "order_id": str(order.id),
            "customer_id": str(customer.id),
            "amount": str(payment.amount),
        },
    )

    return (
        _to_payment_detail(
            payment,
            message="Sandbox payment initiated. This is a local mock flow — no real payment was processed.",
        ),
        False,
    )


def get_order_payments_for_user(
    db: Session,
    *,
    order_id: uuid.UUID,
    user: User,
) -> OrderPaymentsResponse:
    """Return payment records for an order only if the requester is authorized."""
    if user.role == UserRole.RIDER:
        raise NotFoundError("Order not found.")

    order = db.scalar(
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.restaurant), selectinload(Order.payments))
    )
    if order is None:
        raise NotFoundError("Order not found.")
    if user.role == UserRole.CUSTOMER and order.customer_user_id != user.id:
        raise NotFoundError("Order not found.")
    if user.role == UserRole.RESTAURANT and order.restaurant.owner_user_id != user.id:
        raise NotFoundError("Order not found.")

    sorted_payments = sorted(order.payments, key=lambda p: p.created_at, reverse=True)
    effective = compute_effective_payment_status(sorted_payments)

    return OrderPaymentsResponse(
        order_id=order.id,
        order_total=_round_money(order.total),
        effective_payment_status=effective,
        payments=[_to_payment_detail(p) for p in sorted_payments],
    )


def _parse_webhook_payload(raw_body: bytes) -> tuple[dict[str, Any], PaymentWebhookPayload]:
    try:
        raw_json = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BadRequestError("Webhook payload must be valid UTF-8 JSON.") from exc

    if not isinstance(raw_json, dict):
        raise BadRequestError("Webhook payload must be a JSON object.")

    try:
        parsed = PaymentWebhookPayload.model_validate(raw_json)
    except ValidationError as exc:
        details = [
            {
                "field": ".".join(str(p) for p in err.get("loc", [])),
                "message": err.get("msg", "Invalid value"),
            }
            for err in exc.errors()
        ]
        raise BadRequestError("Invalid webhook payload structure.", details=details) from exc

    return raw_json, parsed


def process_payment_webhook(
    db: Session,
    *,
    raw_body: bytes,
    signature_header: str | None,
    settings: Settings,
) -> tuple[WebhookProcessResponse, bool]:
    """Verify HMAC-SHA256 signature and process webhook idempotently inside a transaction.

    Returns (WebhookProcessResponse, is_duplicate).
    """
    # 1. Cryptographic signature & timestamp freshness verification MUST happen first.
    parse_and_verify_webhook_signature(
        raw_body=raw_body,
        signature_header=signature_header,
        settings=settings,
    )

    # 2. Parse and validate webhook JSON contract strictly.
    raw_json, event = _parse_webhook_payload(raw_body)

    # 3. Validate UUID order_id format before touching DB state.
    try:
        target_order_id = uuid.UUID(event.data.order_id)
    except ValueError as exc:
        raise BadRequestError("Webhook data.order_id must be a valid UUID.") from exc

    try:
        incoming_amount = _round_money(Decimal(str(event.data.amount)))
    except (InvalidOperation, ValueError) as exc:
        raise BadRequestError("Webhook data.amount must be a valid positive decimal.") from exc

    # 4. Atomic claim of provider_event_id backed by unique DB constraint.
    now = utc_now()
    webhook_row = WebhookEvent(
        provider_event_id=event.id,
        event_type=event.type,
        processing_status=WebhookProcessingStatus.PENDING,
        payload=raw_json,
        created_at=now,
    )
    try:
        db.add(webhook_row)
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(WebhookEvent).where(WebhookEvent.provider_event_id == event.id)
        )
        logger.info(
            "Duplicate webhook event skipped",
            extra={
                "event_id": event.id,
                "event_type": event.type,
                "existing_status": existing.processing_status.value if existing else "unknown",
            },
        )
        return (
            WebhookProcessResponse(
                status="duplicate",
                event_id=event.id,
                event_type=event.type,
                order_id=event.data.order_id,
                message="Webhook event already received; no duplicate update applied.",
            ),
            True,
        )

    # 5. Lock target order row and validate payment reference & exact amount.
    try:
        order_stmt = select(Order).where(Order.id == target_order_id)
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            order_stmt = order_stmt.with_for_update()

        order = db.scalar(order_stmt)
        if order is None:
            raise NotFoundError("Referenced order was not found.")

        expected_total = _round_money(order.total)
        if incoming_amount != expected_total:
            raise BadRequestError(
                "Webhook payment amount does not match the database order total."
            )

        payment_stmt = (
            select(Payment)
            .where(Payment.order_id == order.id)
            .order_by(Payment.created_at.desc())
        )
        if bind is not None and bind.dialect.name == "postgresql":
            payment_stmt = payment_stmt.with_for_update()
        existing_payments = db.scalars(payment_stmt).all()

        effective_status = compute_effective_payment_status(existing_payments)
        event_type = event.type.strip().lower()

        if event_type == "payment.succeeded":
            if effective_status == PaymentStatus.SUCCESSFUL:
                # Never double-apply success on an already-paid order.
                webhook_row.processing_status = WebhookProcessingStatus.IGNORED
                webhook_row.processed_at = utc_now()
                db.commit()
                return (
                    WebhookProcessResponse(
                        status="ignored",
                        event_id=event.id,
                        event_type=event.type,
                        order_id=str(order.id),
                        payment_status=PaymentStatus.SUCCESSFUL,
                        message="Order is already paid; duplicate success event ignored.",
                    ),
                    False,
                )

            pending_or_failed = next(
                (p for p in existing_payments if p.payment_status == PaymentStatus.PENDING),
                next(
                    (p for p in existing_payments if p.payment_status == PaymentStatus.FAILED),
                    None,
                ),
            )
            if pending_or_failed is not None:
                pending_or_failed.payment_status = PaymentStatus.SUCCESSFUL
                if not pending_or_failed.provider_transaction_id:
                    pending_or_failed.provider_transaction_id = event.id
                pending_or_failed.updated_at = utc_now()
            else:
                db.add(
                    Payment(
                        order_id=order.id,
                        payment_provider="webhook",
                        provider_transaction_id=event.id,
                        amount=expected_total,
                        payment_status=PaymentStatus.SUCCESSFUL,
                        created_at=now,
                        updated_at=utc_now(),
                    )
                )

            webhook_row.processing_status = WebhookProcessingStatus.PROCESSED
            webhook_row.processed_at = utc_now()
            db.commit()

            logger.info(
                "Payment webhook succeeded",
                extra={"event_id": event.id, "order_id": str(order.id), "amount": str(expected_total)},
            )
            return (
                WebhookProcessResponse(
                    status="processed",
                    event_id=event.id,
                    event_type=event.type,
                    order_id=str(order.id),
                    payment_status=PaymentStatus.SUCCESSFUL,
                    message="Payment marked successful. Order is now eligible for restaurant acceptance.",
                ),
                False,
            )

        if event_type == "payment.failed":
            # Out-of-order protection: never overwrite an already-successful payment with failed.
            if effective_status == PaymentStatus.SUCCESSFUL:
                webhook_row.processing_status = WebhookProcessingStatus.IGNORED
                webhook_row.processed_at = utc_now()
                db.commit()
                return (
                    WebhookProcessResponse(
                        status="ignored",
                        event_id=event.id,
                        event_type=event.type,
                        order_id=str(order.id),
                        payment_status=PaymentStatus.SUCCESSFUL,
                        message="Order is already paid; late failure event ignored.",
                    ),
                    False,
                )

            pending = next(
                (p for p in existing_payments if p.payment_status == PaymentStatus.PENDING),
                None,
            )
            if pending is not None:
                pending.payment_status = PaymentStatus.FAILED
                if not pending.provider_transaction_id:
                    pending.provider_transaction_id = event.id
                pending.updated_at = utc_now()
            else:
                db.add(
                    Payment(
                        order_id=order.id,
                        payment_provider="webhook",
                        provider_transaction_id=event.id,
                        amount=expected_total,
                        payment_status=PaymentStatus.FAILED,
                        created_at=now,
                        updated_at=utc_now(),
                    )
                )

            webhook_row.processing_status = WebhookProcessingStatus.PROCESSED
            webhook_row.processed_at = utc_now()
            db.commit()

            logger.info(
                "Payment webhook failed",
                extra={"event_id": event.id, "order_id": str(order.id)},
            )
            return (
                WebhookProcessResponse(
                    status="processed",
                    event_id=event.id,
                    event_type=event.type,
                    order_id=str(order.id),
                    payment_status=PaymentStatus.FAILED,
                    message="Payment failure recorded. Order remains unpaid and cannot be confirmed.",
                ),
                False,
            )

        # Unknown event types are safely acknowledged as ignored.
        webhook_row.processing_status = WebhookProcessingStatus.IGNORED
        webhook_row.processed_at = utc_now()
        db.commit()
        return (
            WebhookProcessResponse(
                status="ignored",
                event_id=event.id,
                event_type=event.type,
                order_id=str(order.id),
                payment_status=effective_status,
                message=f"Unsupported event type '{event.type}' ignored safely.",
            ),
            False,
        )
    except Exception:
        db.rollback()
        raise


def simulate_sandbox_payment(
    db: Session,
    *,
    customer: User,
    payment_id: uuid.UUID,
    outcome: str,
    settings: Settings,
) -> WebhookProcessResponse:
    """Development/sandbox helper that signs and dispatches a webhook internally.

    Disabled in production so only real providers can trigger webhooks there.
    Frontend never receives or handles PAYMENT_WEBHOOK_SECRET.
    """
    if settings.is_production:
        raise ForbiddenError("Sandbox payment simulation is disabled in production.")

    payment = db.scalar(
        select(Payment)
        .where(Payment.id == payment_id)
        .options(selectinload(Payment.order))
    )
    if payment is None or payment.order.customer_user_id != customer.id:
        raise NotFoundError("Payment not found.")

    if payment.payment_status == PaymentStatus.SUCCESSFUL:
        raise ConflictError("Payment has already succeeded.")

    event_type = "payment.succeeded" if outcome == "succeeded" else "payment.failed"
    payload_dict = {
        "id": f"evt_sandbox_{uuid.uuid4().hex}",
        "type": event_type,
        "data": {
            "order_id": str(payment.order_id),
            "amount": float(_round_money(payment.order.total)),
        },
    }
    raw_body = json.dumps(payload_dict, separators=(",", ":")).encode("utf-8")
    sig_header = sign_webhook_payload(raw_body, settings.payment_webhook_secret)

    # Clear current read transaction before executing webhook processing.
    db.commit()

    result, _ = process_payment_webhook(
        db=db,
        raw_body=raw_body,
        signature_header=sig_header,
        settings=settings,
    )
    return result
