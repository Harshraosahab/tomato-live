"""FastAPI application entrypoint and lifecycle management."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import admin_ops, auth, batches, eval as eval_api, orders, payments, restaurants, riders, sla, support, surge
from app.api.dependencies import SettingsDep
from app.api.v1.router import api_v1_router
from app.config.settings import Settings, get_settings
from app.core.constants import SERVICE_DESCRIPTION
from app.core.exceptions import register_exception_handlers
from app.core.logging import get_logger, setup_logging
from app.database.redis import close_redis, init_redis
from app.database.session import dispose_db, init_db
from app.middleware.rate_limit import RateLimitMiddleware
from app.middleware.request_logging import RequestLoggingMiddleware
from app.schemas.common import AppInfoResponse, LivenessResponse, ReadinessResponse
from app.services.health_service import get_app_info, get_liveness, get_readiness
from app.workers.rider_presence_sweeper import presence_sweeper_loop


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the Tomato Live FastAPI application."""
    cfg = settings or get_settings()
    setup_logging(debug=cfg.debug)
    logger = get_logger(__name__)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "Starting application",
            extra={"app_name": cfg.app_name, "environment": cfg.environment},
        )
        init_db(cfg)
        init_redis(cfg)

        stop_event = asyncio.Event()
        sweeper_task: asyncio.Task[None] | None = None
        if cfg.rider_presence_sweeper_enabled and cfg.environment.lower() != "test":
            sweeper_task = asyncio.create_task(
                presence_sweeper_loop(cfg, stop_event),
                name="rider-presence-sweeper",
            )
        try:
            yield
        finally:
            logger.info("Shutting down application")
            stop_event.set()
            if sweeper_task is not None:
                try:
                    await asyncio.wait_for(sweeper_task, timeout=5.0)
                except TimeoutError:
                    sweeper_task.cancel()
                    try:
                        await sweeper_task
                    except asyncio.CancelledError:
                        pass
                except asyncio.CancelledError:
                    pass
            close_redis()
            dispose_db()

    application = FastAPI(
        title=f"{cfg.app_name} API",
        description=SERVICE_DESCRIPTION,
        version=cfg.app_version,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    if settings is not None:
        application.dependency_overrides[get_settings] = lambda: cfg

    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Added before RequestLoggingMiddleware so logs and X-Request-ID wrap 429/503 responses.
    application.add_middleware(RateLimitMiddleware)
    application.add_middleware(RequestLoggingMiddleware)

    register_exception_handlers(application)

    @application.get(
        "/",
        response_model=AppInfoResponse,
        tags=["Root"],
        summary="Application information",
    )
    def root(app_settings: SettingsDep) -> dict[str, str]:
        """Return basic Tomato Live application metadata."""
        return get_app_info(app_settings)

    @application.get(
        "/health",
        response_model=LivenessResponse,
        tags=["Health & Status"],
        summary="Liveness check",
    )
    def health(app_settings: SettingsDep) -> dict[str, str]:
        """Return application liveness status."""
        return get_liveness(app_settings)

    @application.get(
        "/health/ready",
        response_model=ReadinessResponse,
        tags=["Health & Status"],
        responses={
            status.HTTP_503_SERVICE_UNAVAILABLE: {
                "model": ReadinessResponse,
                "description": "One or more required dependencies are unavailable.",
            }
        },
        summary="Readiness check",
    )
    def health_ready(app_settings: SettingsDep) -> JSONResponse:
        """Check actual PostgreSQL and Redis connectivity."""
        is_ready, payload = get_readiness(app_settings)
        http_status = (
            status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        return JSONResponse(status_code=http_status, content=payload)

    application.include_router(auth.router)
    application.include_router(restaurants.router)
    application.include_router(orders.router)
    application.include_router(payments.router)
    application.include_router(riders.router)
    application.include_router(batches.router)
    application.include_router(surge.router)
    application.include_router(sla.router)
    application.include_router(support.router)
    application.include_router(admin_ops.router)
    application.include_router(eval_api.router)
    application.include_router(api_v1_router)

    return application


app = create_app()
