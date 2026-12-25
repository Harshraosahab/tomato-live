"""Shared Pydantic v2 response schemas."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    """Inner error structure matching the API error specification."""

    code: str
    message: str
    details: list[dict[str, Any]] = Field(default_factory=list)


class ErrorResponse(BaseModel):
    """Standardized API error envelope."""

    success: Literal[False] = False
    error: ErrorBody


class AppInfoResponse(BaseModel):
    """Basic application metadata returned by GET /."""

    name: str
    description: str
    version: str
    environment: str
    status: str
    api_prefix: str
    docs_url: str


class LivenessResponse(BaseModel):
    """Liveness check payload returned by GET /health."""

    status: Literal["alive"] = "alive"
    service: str
    version: str
    timestamp: str


class DependencyStatus(BaseModel):
    """Connectivity report for a required backing service."""

    status: Literal["up", "down"]
    latency_ms: float
    message: str


class ReadinessResponse(BaseModel):
    """Readiness check payload returned by GET /health/ready."""

    status: Literal["ready", "not_ready"]
    service: str
    timestamp: str
    dependencies: dict[str, DependencyStatus]
