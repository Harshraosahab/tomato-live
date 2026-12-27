"""Centralized application settings powered by Pydantic v2."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE_PATH = BACKEND_DIR / ".env"


class Settings(BaseSettings):
    """Typed environment configuration for the Tomato Live backend."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE_PATH,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = Field(default="Tomato Live", alias="APP_NAME")
    app_version: str = Field(default="0.1.0", alias="APP_VERSION")
    environment: str = Field(default="development", alias="ENVIRONMENT")
    debug: bool = Field(default=True, alias="DEBUG")

    # Infrastructure
    database_url: str = Field(
        default="postgresql+psycopg://postgres:password@localhost:5432/tomato_live",
        alias="DATABASE_URL",
    )
    db_pool_size: int = Field(default=5, ge=1, le=50, alias="DB_POOL_SIZE")
    db_max_overflow: int = Field(default=10, ge=0, le=100, alias="DB_MAX_OVERFLOW")
    db_pool_recycle: int = Field(default=1800, ge=60, alias="DB_POOL_RECYCLE")
    db_connect_timeout: int = Field(default=2, ge=1, le=30, alias="DB_CONNECT_TIMEOUT")

    redis_url: str = Field(default="redis://localhost:6379/0", alias="REDIS_URL")
    redis_socket_timeout: float = Field(
        default=1.5, gt=0.1, le=30.0, alias="REDIS_SOCKET_TIMEOUT"
    )

    # Authentication & integration settings
    jwt_secret_key: str = Field(
        default="replace_with_a_secure_random_secret",
        alias="JWT_SECRET_KEY",
    )
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    access_token_expire_minutes: int = Field(
        default=30, ge=1, alias="ACCESS_TOKEN_EXPIRE_MINUTES"
    )
    payment_webhook_secret: str = Field(default="", alias="PAYMENT_WEBHOOK_SECRET")
    webhook_timestamp_tolerance_seconds: int = Field(
        default=300,
        ge=1,
        le=3600,
        alias="WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS",
    )
    rider_stale_after_seconds: int = Field(
        default=60,
        ge=10,
        le=3600,
        alias="RIDER_STALE_AFTER_SECONDS",
    )
    rider_presence_sweep_interval_seconds: int = Field(
        default=15,
        ge=1,
        le=300,
        alias="RIDER_PRESENCE_SWEEP_INTERVAL_SECONDS",
    )
    rider_presence_sweeper_enabled: bool = Field(
        default=True,
        alias="RIDER_PRESENCE_SWEEPER_ENABLED",
    )
    # Background Dispatch Queue & Offers
    dispatch_stream_key: str = Field(
        default="dispatch:jobs",
        alias="DISPATCH_STREAM_KEY",
    )
    dispatch_consumer_group: str = Field(
        default="dispatch_workers",
        alias="DISPATCH_CONSUMER_GROUP",
    )
    dispatch_consumer_name: str = Field(
        default="",
        alias="DISPATCH_CONSUMER_NAME",
    )
    dispatch_search_radius_km: float = Field(
        default=10.0,
        gt=0.0,
        le=100.0,
        alias="DISPATCH_SEARCH_RADIUS_KM",
    )
    dispatch_max_candidates: int = Field(
        default=20,
        ge=1,
        le=200,
        alias="DISPATCH_MAX_CANDIDATES",
    )
    dispatch_offer_expiry_seconds: int = Field(
        default=30,
        ge=5,
        le=300,
        alias="DISPATCH_OFFER_EXPIRY_SECONDS",
    )
    dispatch_job_max_retries: int = Field(
        default=3,
        ge=0,
        le=20,
        alias="DISPATCH_JOB_MAX_RETRIES",
    )
    dispatch_pending_idle_ms: int = Field(
        default=5000,
        ge=1000,
        le=300000,
        alias="DISPATCH_PENDING_IDLE_MS",
    )
    dispatch_worker_block_ms: int = Field(
        default=1000,
        ge=100,
        le=10000,
        alias="DISPATCH_WORKER_BLOCK_MS",
    )
    dispatch_worker_poll_interval_seconds: float = Field(
        default=1.0,
        gt=0.1,
        le=30.0,
        alias="DISPATCH_WORKER_POLL_INTERVAL_SECONDS",
    )
    dispatch_outbox_batch_size: int = Field(
        default=20,
        ge=1,
        le=200,
        alias="DISPATCH_OUTBOX_BATCH_SIZE",
    )
    dispatch_outbox_base_backoff_seconds: float = Field(
        default=2.0,
        gt=0.0,
        le=60.0,
        alias="DISPATCH_OUTBOX_BASE_BACKOFF_SECONDS",
    )
    dispatch_outbox_max_backoff_seconds: float = Field(
        default=60.0,
        ge=1.0,
        le=3600.0,
        alias="DISPATCH_OUTBOX_MAX_BACKOFF_SECONDS",
    )
    dispatch_event_dedup_ttl_seconds: int = Field(
        default=86400,
        ge=60,
        le=604800,
        alias="DISPATCH_EVENT_DEDUP_TTL_SECONDS",
    )
    # Real-Time Order Tracking (SSE) & ETA
    eta_average_speed_kmh: float = Field(
        default=25.0,
        gt=1.0,
        le=120.0,
        alias="ETA_AVERAGE_SPEED_KMH",
    )
    tracking_sse_heartbeat_seconds: float = Field(
        default=15.0,
        gt=0.5,
        le=120.0,
        alias="TRACKING_SSE_HEARTBEAT_SECONDS",
    )
    tracking_event_history_maxlen: int = Field(
        default=200,
        ge=20,
        le=1000,
        alias="TRACKING_EVENT_HISTORY_MAXLEN",
    )
    tracking_event_history_ttl_seconds: int = Field(
        default=86400,
        ge=300,
        le=604800,
        alias="TRACKING_EVENT_HISTORY_TTL_SECONDS",
    )
    tracking_channel_prefix: str = Field(
        default="order:tracking:",
        alias="TRACKING_CHANNEL_PREFIX",
    )
    # AI-Powered Order Support
    ai_api_key: str = Field(default="", alias="AI_API_KEY")
    ai_provider: str = Field(default="auto", alias="AI_PROVIDER")
    ai_model: str = Field(default="gpt-4o-mini", alias="AI_MODEL")
    ai_base_url: str = Field(default="https://api.openai.com/v1", alias="AI_BASE_URL")
    ai_timeout_seconds: float = Field(
        default=10.0,
        gt=0.5,
        le=60.0,
        alias="AI_TIMEOUT_SECONDS",
    )
    support_max_question_length: int = Field(
        default=1000,
        ge=50,
        le=4000,
        alias="SUPPORT_MAX_QUESTION_LENGTH",
    )
    support_max_history_messages: int = Field(
        default=20,
        ge=2,
        le=100,
        alias="SUPPORT_MAX_HISTORY_MESSAGES",
    )
    delay_acceptance_minutes: int = Field(
        default=5,
        ge=1,
        le=120,
        alias="DELAY_ACCEPTANCE_MINUTES",
    )
    delay_preparation_minutes: int = Field(
        default=25,
        ge=1,
        le=180,
        alias="DELAY_PREPARATION_MINUTES",
    )
    delay_rider_wait_minutes: int = Field(
        default=5,
        ge=1,
        le=120,
        alias="DELAY_RIDER_WAIT_MINUTES",
    )
    delay_rider_pickup_minutes: int = Field(
        default=15,
        ge=1,
        le=120,
        alias="DELAY_RIDER_PICKUP_MINUTES",
    )
    delay_in_transit_minutes: int = Field(
        default=30,
        ge=1,
        le=180,
        alias="DELAY_IN_TRANSIT_MINUTES",
    )
    # Smart Order Batching (optional; disabled by default)
    batching_enabled: bool = Field(default=False, alias="BATCHING_ENABLED")
    batch_max_orders: int = Field(default=2, ge=2, le=5, alias="BATCH_MAX_ORDERS")
    batch_max_pickup_distance_km: float = Field(
        default=2.0,
        gt=0.0,
        le=50.0,
        alias="BATCH_MAX_PICKUP_DISTANCE_KM",
    )
    batch_max_delivery_distance_km: float = Field(
        default=3.0,
        gt=0.0,
        le=50.0,
        alias="BATCH_MAX_DELIVERY_DISTANCE_KM",
    )
    batch_max_route_distance_km: float = Field(
        default=12.0,
        gt=0.0,
        le=100.0,
        alias="BATCH_MAX_ROUTE_DISTANCE_KM",
    )
    batch_max_wait_seconds: int = Field(
        default=120,
        ge=0,
        le=1800,
        alias="BATCH_MAX_WAIT_SECONDS",
    )
    # Surge-Aware Dispatch (priority only; NEVER alters customer pricing)
    surge_dispatch_enabled: bool = Field(default=False, alias="SURGE_DISPATCH_ENABLED")
    surge_zone_radius_km: float = Field(
        default=3.0,
        gt=0.0,
        le=50.0,
        alias="SURGE_ZONE_RADIUS_KM",
    )
    surge_lookback_minutes: int = Field(
        default=15,
        ge=1,
        le=240,
        alias="SURGE_LOOKBACK_MINUTES",
    )
    surge_min_orders: int = Field(
        default=3,
        ge=1,
        le=100,
        alias="SURGE_MIN_ORDERS",
    )
    surge_high_threshold: float = Field(
        default=2.0,
        gt=1.0,
        le=20.0,
        alias="SURGE_HIGH_THRESHOLD",
    )
    surge_medium_threshold: float = Field(
        default=1.3,
        ge=1.0,
        le=20.0,
        alias="SURGE_MEDIUM_THRESHOLD",
    )
    surge_max_priority_multiplier: float = Field(
        default=2.0,
        ge=1.0,
        le=5.0,
        alias="SURGE_MAX_PRIORITY_MULTIPLIER",
    )
    surge_refresh_interval_seconds: int = Field(
        default=30,
        ge=5,
        le=600,
        alias="SURGE_REFRESH_INTERVAL_SECONDS",
    )
    surge_max_wait_seconds: int = Field(
        default=180,
        ge=10,
        le=3600,
        alias="SURGE_MAX_WAIT_SECONDS",
    )
    # Distributed API Rate Limiting (Redis/Memurai Lua atomic fixed window)
    rate_limit_enabled: bool = Field(default=True, alias="RATE_LIMIT_ENABLED")
    rate_limit_redis_fail_open: bool = Field(default=True, alias="RATE_LIMIT_REDIS_FAIL_OPEN")
    rate_limit_trust_proxy_headers: bool = Field(
        default=False,
        alias="RATE_LIMIT_TRUST_PROXY_HEADERS",
    )
    rate_limit_login_per_min: int = Field(default=5, ge=1, le=1000, alias="RATE_LIMIT_LOGIN_PER_MIN")
    rate_limit_register_per_hour: int = Field(
        default=5, ge=1, le=1000, alias="RATE_LIMIT_REGISTER_PER_HOUR"
    )
    rate_limit_payment_init_per_min: int = Field(
        default=10, ge=1, le=1000, alias="RATE_LIMIT_PAYMENT_INIT_PER_MIN"
    )
    rate_limit_payment_webhook_per_min: int = Field(
        default=120, ge=1, le=5000, alias="RATE_LIMIT_PAYMENT_WEBHOOK_PER_MIN"
    )
    rate_limit_support_per_min: int = Field(
        default=10, ge=1, le=1000, alias="RATE_LIMIT_SUPPORT_PER_MIN"
    )
    rate_limit_order_create_per_min: int = Field(
        default=20, ge=1, le=1000, alias="RATE_LIMIT_ORDER_CREATE_PER_MIN"
    )
    rate_limit_rider_location_per_min: int = Field(
        default=15, ge=1, le=1000, alias="RATE_LIMIT_RIDER_LOCATION_PER_MIN"
    )
    rate_limit_general_auth_per_min: int = Field(
        default=120, ge=1, le=10000, alias="RATE_LIMIT_GENERAL_AUTH_PER_MIN"
    )
    rate_limit_general_anon_per_min: int = Field(
        default=60, ge=1, le=10000, alias="RATE_LIMIT_GENERAL_ANON_PER_MIN"
    )
    # SLA-Aware Priority Dispatch (priority only; NEVER changes customer pricing)
    sla_priority_enabled: bool = Field(default=False, alias="SLA_PRIORITY_ENABLED")
    sla_default_preparation_minutes: int = Field(
        default=20, ge=1, le=180, alias="SLA_DEFAULT_PREPARATION_MINUTES"
    )
    sla_default_delivery_minutes: int = Field(
        default=30, ge=1, le=240, alias="SLA_DEFAULT_DELIVERY_MINUTES"
    )
    sla_critical_threshold_minutes: int = Field(
        default=5, ge=1, le=60, alias="SLA_CRITICAL_THRESHOLD_MINUTES"
    )
    sla_high_threshold_minutes: int = Field(
        default=10, ge=1, le=120, alias="SLA_HIGH_THRESHOLD_MINUTES"
    )
    sla_medium_threshold_minutes: int = Field(
        default=20, ge=1, le=180, alias="SLA_MEDIUM_THRESHOLD_MINUTES"
    )
    sla_max_priority_boost: float = Field(
        default=5.0, ge=0.5, le=20.0, alias="SLA_MAX_PRIORITY_BOOST"
    )
    sla_priority_refresh_seconds: int = Field(
        default=30, ge=5, le=600, alias="SLA_PRIORITY_REFRESH_SECONDS"
    )
    eval_actors_enabled: bool = Field(default=False, alias="EVAL_ACTORS_ENABLED")

    # CORS
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "https://tomato-live-5mq9yjn6k-harsh-project1.vercel.app",
        ],
        alias="CORS_ORIGINS",
    )

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        """Ensure PostgreSQL URLs use the installed psycopg v3 SQLAlchemy driver."""
        if isinstance(value, str):
            url = value.strip()
            if len(url) >= 2 and url[0] == url[-1] and url[0] in {'"', "'"}:
                url = url[1:-1].strip()
            lowered = url.lower()
            for prefix in ("postgres://", "postgresql://", "postgresql+psycopg2://"):
                if lowered.startswith(prefix):
                    return "postgresql+psycopg://" + url[len(prefix) :]
            return url
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        """Accept either a comma-separated string or list, stripping trailing slashes."""
        raw_items = value.split(",") if isinstance(value, str) else list(value)
        normalized: list[str] = []
        for item in raw_items:
            origin = str(item).strip().rstrip("/")
            if origin and origin not in normalized:
                normalized.append(origin)
        return normalized

    @property
    def is_production(self) -> bool:
        """Return True when running in production mode."""
        return self.environment.lower() == "production"


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
