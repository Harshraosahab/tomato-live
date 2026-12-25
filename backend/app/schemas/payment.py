"""Pydantic v2 schemas for payment initiation, status, sandbox simulation, and webhooks."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import PaymentStatus


class PaymentInitiateRequest(BaseModel):
    """Customer request to initiate a payment for an order.

    Amount is ALWAYS derived from the authoritative database Order.total.
    """

    order_id: uuid.UUID


class SandboxSimulateRequest(BaseModel):
    """Local development/sandbox outcome trigger (disabled in production)."""

    outcome: Literal["succeeded", "failed"] = "succeeded"


class PaymentDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    payment_provider: str
    provider_transaction_id: str | None
    amount: Decimal
    payment_status: PaymentStatus
    is_sandbox: bool = True
    message: str | None = None
    created_at: datetime
    updated_at: datetime


class OrderPaymentsResponse(BaseModel):
    order_id: uuid.UUID
    order_total: Decimal
    effective_payment_status: PaymentStatus
    payments: list[PaymentDetailResponse]


class WebhookEventData(BaseModel):
    """Payload `data` object matching the AccioJob Round 2 contract.

    Extra optional fields are accepted without becoming mandatory.
    """

    model_config = ConfigDict(extra="allow")

    order_id: str = Field(..., min_length=1)
    amount: Decimal = Field(..., gt=Decimal("0"))


class PaymentWebhookPayload(BaseModel):
    """Official webhook JSON contract for POST /api/payments/webhook."""

    model_config = ConfigDict(extra="allow")

    id: str = Field(..., min_length=1, max_length=160)
    type: str = Field(..., min_length=1, max_length=120)
    data: WebhookEventData


class WebhookProcessResponse(BaseModel):
    status: Literal["processed", "duplicate", "ignored"]
    event_id: str
    event_type: str
    order_id: str | None = None
    payment_status: PaymentStatus | None = None
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
