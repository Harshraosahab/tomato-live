"""Pydantic v2 schemas for Payment, DispatchOffer, IdempotencyRecord, WebhookEvent, and SupportConversation."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    ConversationStatus,
    DispatchOfferStatus,
    PaymentStatus,
    WebhookProcessingStatus,
)


class PaymentCreate(BaseModel):
    order_id: uuid.UUID
    payment_provider: str = Field(..., min_length=2, max_length=64)
    provider_transaction_id: str | None = Field(default=None, max_length=160)
    amount: Decimal = Field(..., gt=Decimal("0"))


class PaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    payment_provider: str
    provider_transaction_id: str | None
    amount: Decimal
    payment_status: PaymentStatus
    created_at: datetime
    updated_at: datetime


class DispatchOfferResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    rider_id: uuid.UUID
    offer_status: DispatchOfferStatus
    expires_at: datetime
    accepted_at: datetime | None
    created_at: datetime


class IdempotencyRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    idempotency_key: str
    user_id: uuid.UUID
    request_fingerprint: str
    stored_response: dict[str, Any] | None
    created_at: datetime


class WebhookEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    provider_event_id: str
    event_type: str
    processing_status: WebhookProcessingStatus
    payload: dict[str, Any]
    created_at: datetime
    processed_at: datetime | None


class SupportConversationCreate(BaseModel):
    customer_user_id: uuid.UUID
    order_id: uuid.UUID | None = None


class SupportConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    customer_user_id: uuid.UUID
    order_id: uuid.UUID | None
    conversation_status: ConversationStatus
    created_at: datetime
    updated_at: datetime
