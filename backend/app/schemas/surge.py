"""Pydantic v2 schemas for Part 12 surge-aware dispatch monitoring."""

from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import StrEnum


class SurgeLevel(StrEnum):
    """Canonical geographic demand-vs-supply surge classifications."""

    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    NORMAL = "NORMAL"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class SurgeZoneMetricsResponse(BaseModel):
    """Privacy-safe demand/supply snapshot for a geographic grid zone."""

    zone_id: str
    center_lat: float
    center_lng: float
    radius_km: float
    demand_count: int = Field(ge=0)
    available_supply_count: int = Field(ge=0)
    busy_supply_count: int = Field(ge=0)
    demand_to_supply_ratio: float | None = None
    zero_supply: bool = False
    surge_level: SurgeLevel
    priority_multiplier: float = Field(ge=1.0)
    explanation: str
    calculated_at: datetime
    data_fresh: bool = True
    cached: bool = False


class SurgeMetricsSummaryResponse(BaseModel):
    """System-wide surge dispatch metrics for operations admins (no customer PII)."""

    surge_dispatch_enabled: bool
    batching_enabled: bool
    zone_radius_km: float
    lookback_minutes: int
    min_orders_threshold: int
    medium_threshold: float
    high_threshold: float
    max_priority_multiplier: float
    max_wait_seconds: int
    total_zones: int
    total_eligible_demand: int
    total_available_supply: int
    highest_surge_level: SurgeLevel
    level_counts: dict[str, int] = Field(default_factory=dict)
    pricing_note: str = (
        "Surge-aware dispatch adjusts rider assignment priority only; customer order prices are never modified."
    )
    calculated_at: datetime
    cached: bool = False
    zones: list[SurgeZoneMetricsResponse] = Field(default_factory=list)


class RiderDispatchPriorityResponse(BaseModel):
    """Safe, privacy-preserving dispatch priority summary for the authenticated rider."""

    surge_dispatch_enabled: bool
    rider_location_available: bool
    zone_id: str | None = None
    surge_level: SurgeLevel = SurgeLevel.NORMAL
    priority_multiplier: float = 1.0
    available_supply_count: int | None = None
    explanation: str
    calculated_at: datetime
