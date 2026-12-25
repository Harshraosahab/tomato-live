"""FastAPI middleware enforcing centralized Redis-backed API rate limits (Part 13)."""

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.config.settings import Settings, get_settings
from app.database.redis import get_redis, get_redis_client
from app.services.rate_limit_service import (
    check_rate_limit,
    extract_client_ip,
    resolve_authenticated_identity,
    resolve_policy,
)


def _resolve_settings(request: Request) -> Settings:
    override = request.app.dependency_overrides.get(get_settings)
    if override is not None:
        return override()
    return get_settings()


def _resolve_redis(request: Request):
    override = request.app.dependency_overrides.get(get_redis)
    if override is not None:
        return override()
    return get_redis_client()


def _should_enforce(settings: Settings) -> bool:
    if not settings.rate_limit_enabled:
        return False
    # Preserve existing Part 1–12 tests running under ENVIRONMENT=test unless explicitly enabled.
    if (
        settings.environment.lower() == "test"
        and "rate_limit_enabled" not in settings.model_fields_set
    ):
        return False
    return True


def _apply_rate_headers(response: Response, decision) -> None:
    response.headers["X-RateLimit-Limit"] = str(decision.limit)
    response.headers["X-RateLimit-Remaining"] = str(decision.remaining)
    response.headers["X-RateLimit-Reset"] = str(decision.reset_at)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Apply route-specific and general distributed rate limits with safe error envelopes."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        settings = _resolve_settings(request)
        if not _should_enforce(settings):
            return await call_next(request)

        auth_identity = resolve_authenticated_identity(request, settings)
        policy = resolve_policy(
            request.method,
            request.url.path,
            has_auth=auth_identity is not None,
            settings=settings,
        )
        if policy is None:
            return await call_next(request)

        if policy.scope == "user_or_ip" and auth_identity is not None:
            raw_identity = auth_identity
        else:
            raw_identity = f"ip:{extract_client_ip(request, settings)}"

        redis = _resolve_redis(request)
        decision = check_rate_limit(
            redis,
            policy=policy,
            raw_identity=raw_identity,
            settings=settings,
        )

        if not decision.allowed:
            if decision.redis_unavailable:
                resp = JSONResponse(
                    status_code=503,
                    content={
                        "success": False,
                        "error": {
                            "code": "SERVICE_UNAVAILABLE",
                            "message": "Rate limiting service is temporarily unavailable.",
                            "details": [],
                        },
                    },
                )
                return resp

            resp = JSONResponse(
                status_code=429,
                content={
                    "success": False,
                    "error": {
                        "code": "RATE_LIMIT_EXCEEDED",
                        "message": "Too many requests. Please try again shortly.",
                        "details": [],
                    },
                },
            )
            _apply_rate_headers(resp, decision)
            resp.headers["Retry-After"] = str(decision.retry_after)
            return resp

        response = await call_next(request)
        if not decision.redis_unavailable:
            _apply_rate_headers(response, decision)
        return response
