"""Payment initiation, status retrieval, sandbox completion, and HMAC webhook endpoints."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.api.auth_dependencies import CurrentUserDep, require_customer
from app.api.dependencies import DbSessionDep, SettingsDep
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.payment import (
    OrderPaymentsResponse,
    PaymentDetailResponse,
    PaymentInitiateRequest,
    PaymentWebhookPayload,
    SandboxSimulateRequest,
    WebhookProcessResponse,
)
from app.services.payment_service import (
    get_order_payments_for_user,
    initiate_payment,
    process_payment_webhook,
    simulate_sandbox_payment,
)

router = APIRouter(prefix="/api/payments", tags=["Payments & Webhooks"])


@router.post(
    "/initiate",
    response_model=PaymentDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Initiate a sandbox payment for a customer order",
    description=(
        "Creates (or reuses an active pending) sandbox `Payment` record using the "
        "authoritative database `Order.total`. Does NOT charge a real card and does NOT "
        "allow the customer to supply an amount or mark the payment successful."
    ),
    responses={
        status.HTTP_200_OK: {
            "model": PaymentDetailResponse,
            "description": "Existing pending payment reused.",
        },
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
    },
)
def initiate_order_payment(
    payload: PaymentInitiateRequest,
    response: Response,
    db: DbSessionDep,
    customer: Annotated[User, Depends(require_customer)],
) -> PaymentDetailResponse:
    """Initiate a pending sandbox payment for an unpaid order owned by the customer."""
    payment, reused = initiate_payment(db=db, customer=customer, order_id=payload.order_id)
    response.status_code = status.HTTP_200_OK if reused else status.HTTP_201_CREATED
    return payment


@router.get(
    "/orders/{order_id}",
    response_model=OrderPaymentsResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve payment records and status for an order",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
def get_order_payments(
    order_id: uuid.UUID,
    db: DbSessionDep,
    current_user: CurrentUserDep,
) -> OrderPaymentsResponse:
    """Return payment history and effective status for an authorized order."""
    return get_order_payments_for_user(db=db, order_id=order_id, user=current_user)


@router.post(
    "/{payment_id}/sandbox-simulate",
    response_model=WebhookProcessResponse,
    status_code=status.HTTP_200_OK,
    summary="Simulate a local sandbox payment webhook (non-production only)",
    description=(
        "Local development/sandbox helper only (disabled when `ENVIRONMENT=production`). "
        "Constructs and signs a webhook payload server-side using `PAYMENT_WEBHOOK_SECRET` "
        "and routes it through the exact same HMAC-SHA256 verification and idempotent "
        "processing pipeline as `POST /api/payments/webhook`. No real money is charged."
    ),
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_403_FORBIDDEN: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
    },
)
def sandbox_simulate_payment(
    payment_id: uuid.UUID,
    payload: SandboxSimulateRequest,
    db: DbSessionDep,
    settings: SettingsDep,
    customer: Annotated[User, Depends(require_customer)],
) -> WebhookProcessResponse:
    """Complete or fail a pending sandbox payment through the verified webhook pipeline."""
    return simulate_sandbox_payment(
        db=db,
        customer=customer,
        payment_id=payment_id,
        outcome=payload.outcome,
        settings=settings,
    )


@router.post(
    "/webhook",
    response_model=WebhookProcessResponse,
    status_code=status.HTTP_200_OK,
    summary="Verified HMAC-SHA256 payment webhook receiver",
    description=(
        "Official AccioJob Round 2 webhook contract. Verifies "
        "`X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256>` using "
        "`HMAC-SHA256(PAYMENT_WEBHOOK_SECRET, \"<t>.<raw_body>\")` with constant-time "
        "comparison and timestamp freshness check. Deduplicates events using `webhook_events.provider_event_id`."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": PaymentWebhookPayload.model_json_schema(),
                    "example": {
                        "id": "evt_123",
                        "type": "payment.succeeded",
                        "data": {"order_id": "00000000-0000-0000-0000-000000000000", "amount": 500},
                    },
                }
            },
        }
    },
    responses={
        status.HTTP_400_BAD_REQUEST: {"model": ErrorResponse},
        status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
        status.HTTP_404_NOT_FOUND: {"model": ErrorResponse},
    },
)
async def payment_webhook(
    request: Request,
    response: Response,
    db: DbSessionDep,
    settings: SettingsDep,
    x_signature: Annotated[str | None, Header(alias="X-Signature")] = None,
) -> WebhookProcessResponse:
    """Receive and idempotently process signed payment webhook events."""
    raw_body = await request.body()
    result, is_duplicate = process_payment_webhook(
        db=db,
        raw_body=raw_body,
        signature_header=x_signature,
        settings=settings,
    )
    if is_duplicate:
        response.headers["X-Webhook-Duplicate"] = "true"
    return result
