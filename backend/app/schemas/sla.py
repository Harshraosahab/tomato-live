"""Pydantic v2 schemas for Part 14 SLA-aware priority dispatch monitoring."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import ExternalOrderStatus, OrderStatus, StrEnum
from app.schemas.surge import SurgeLevel


class SlaRiskLevel(StrEnum):
    """Canonical SLA deadline risk classifications."""

    NORMAL = "NORMAL"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"
    BREACHED = "BREACHED"
    UNKNOWN = "UNKNOWN"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class SlaOrderSummaryResponse(BaseModel):
    """Privacy-safe operational SLA view for an order (no customer PII or private GPS)."""

    order_id: uuid.UUID
    order_status: OrderStatus
    external_status: ExternalOrderStatus
    dispatch_state: str  # "pending_dispatch" | "assigned" | "batched" | "completed_or_cancelled"
    is_batched: bool = False
    sla_deadline: datetime | None = None
    remaining_seconds: int | None = None
    overdue_seconds: int = 0
    sla_risk_level: SlaRiskLevel
    preparation_delay_minutes: float = 0.0
    surge_level: SurgeLevel = SurgeLevel.NORMAL
    priority_score: float = Field(ge=0.0)
    is_approximate: bool = True
    explanation: str


class PaginatedSlaOrdersResponse(BaseModel):
    items: list[SlaOrderSummaryResponse] = Field(default_factory=list)
    total: int
    page: int
    page_size: int
    total_pages: int


class SlaMetricsSummaryResponse(BaseModel):
    """System-wide SLA dispatch metrics (ADMIN only, zero customer PII)."""

    sla_priority_enabled: bool
    surge_dispatch_enabled: bool
    batching_enabled: bool
    eligible_order_count: int
    at_risk_count: int
    risk_counts: dict[str, int] = Field(default_factory=dict)
    avg_remaining_seconds: float | None = None
    pricing_note: str = (
        "SLA-aware priority dispatch adjusts assignment ordering only; customer order prices are never modified."
    )
    calculated_at: datetime
    orders: list[SlaOrderSummaryResponse] = Field(default_factory=list)
