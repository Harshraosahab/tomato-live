"""Health and readiness endpoints for API v1."""

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from app.api.dependencies import SettingsDep
from app.schemas.common import AppInfoResponse, LivenessResponse, ReadinessResponse
from app.services.health_service import get_app_info, get_liveness, get_readiness

router = APIRouter(tags=["Health & Status"])


@router.get(
    "/",
    response_model=AppInfoResponse,
    summary="API v1 service metadata",
)
def v1_info(settings: SettingsDep) -> dict[str, str]:
    """Return basic application metadata under the versioned API prefix."""
    return get_app_info(settings)


@router.get(
    "/health",
    response_model=LivenessResponse,
    summary="Liveness check",
)
def liveness_check(settings: SettingsDep) -> dict[str, str]:
    """Return lightweight process liveness status."""
    return get_liveness(settings)


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ReadinessResponse,
            "description": "One or more required dependencies are unavailable.",
        }
    },
    summary="Readiness check",
)
def readiness_check(settings: SettingsDep) -> JSONResponse:
    """Verify actual PostgreSQL and Redis connectivity.

    Returns HTTP 200 only when both PostgreSQL and Redis are reachable;
    otherwise returns HTTP 503 with per-dependency diagnostics.
    """
    is_ready, payload = get_readiness(settings)
    http_status = (
        status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE
    )
    return JSONResponse(status_code=http_status, content=payload)
