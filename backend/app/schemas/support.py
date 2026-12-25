"""Pydantic v2 schemas for Part 10 AI-powered order support."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.models.enums import ConversationStatus, ExternalOrderStatus, OrderStatus, StrEnum


class DelayCategory(StrEnum):
    """Canonical evidence-based delivery delay classification categories."""

    PAYMENT_PENDING = "PAYMENT_PENDING"
    RESTAURANT_ACCEPTANCE_DELAY = "RESTAURANT_ACCEPTANCE_DELAY"
    PREPARATION_DELAY = "PREPARATION_DELAY"
    WAITING_FOR_RIDER = "WAITING_FOR_RIDER"
    RIDER_ASSIGNMENT_DELAY = "RIDER_ASSIGNMENT_DELAY"
    RIDER_PICKUP_DELAY = "RIDER_PICKUP_DELAY"
    IN_TRANSIT_DELAY = "IN_TRANSIT_DELAY"
    LOCATION_UNAVAILABLE = "LOCATION_UNAVAILABLE"
    NO_DELAY_DETECTED = "NO_DELAY_DETECTED"
    UNKNOWN = "UNKNOWN"


class DelayClassificationResult(BaseModel):
    """Structured delay classification grounded in actual order/dispatch/tracking data."""

    category: DelayCategory
    explanation: str
    evidence: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    is_approximate: bool = True


class SupportAskRequest(BaseModel):
    """Request body for POST /api/support/ask."""

    question: str = Field(..., min_length=1, max_length=4000)
    order_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None

    @field_validator("question", mode="before")
    @classmethod
    def strip_question(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("Question must be a text string.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Question cannot be blank.")
        return cleaned


class SupportAskResponse(BaseModel):
    """Structured response for POST /api/support/ask."""

    answer: str
    conversation_id: uuid.UUID
    order_id: uuid.UUID | None = None
    order_status: OrderStatus | None = None
    external_status: ExternalOrderStatus | None = None
    eta: dict[str, Any] | None = None
    delay_classification: DelayClassificationResult | None = None
    tools_used: list[str] = Field(default_factory=list)
    grounded_in_order_data: bool = False
    needs_clarification: bool = False
    candidate_order_ids: list[uuid.UUID] = Field(default_factory=list)
    provider: str = "deterministic_fallback"
    created_at: datetime


class SupportMessageResponse(BaseModel):
    """Single persisted message turn inside a support conversation."""

    id: uuid.UUID
    sender_role: str
    content: str
    order_id: uuid.UUID | None = None
    delay_category: str | None = None
    tools_used: list[str] = Field(default_factory=list)
    grounded_in_order_data: bool = False
    provider: str = "deterministic_fallback"
    created_at: datetime


class SupportConversationSummary(BaseModel):
    """Summary item for listing a user's support conversations."""

    id: uuid.UUID
    order_id: uuid.UUID | None = None
    conversation_status: ConversationStatus
    message_count: int = 0
    created_at: datetime
    updated_at: datetime


class SupportConversationDetailResponse(BaseModel):
    """Full support conversation with bounded persisted message history."""

    id: uuid.UUID
    order_id: uuid.UUID | None = None
    conversation_status: ConversationStatus
    messages: list[SupportMessageResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
