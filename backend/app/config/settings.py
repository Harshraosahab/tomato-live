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

    # Future authentication & integration placeholders (unused in Part 1)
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
    ai_api_key: str = Field(default="", alias="AI_API_KEY")
    eval_actors_enabled: bool = Field(default=False, alias="EVAL_ACTORS_ENABLED")

    # CORS
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173"],
        alias="CORS_ORIGINS",
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        """Accept either a comma-separated string or a list of origins."""
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return [str(origin).strip() for origin in value if str(origin).strip()]

    @property
    def is_production(self) -> bool:
        """Return True when running in production mode."""
        return self.environment.lower() == "production"


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
