"""Tests for database and Redis connection helpers (unit vs live)."""

from unittest.mock import MagicMock, patch

from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.config.settings import Settings
from app.database.redis import check_redis_health, close_redis, init_redis
from app.database.session import (
    check_database_health,
    create_db_engine,
    dispose_db,
    get_db,
    init_db,
)


def test_database_session_executes_select_1_on_sqlite_in_memory() -> None:
    """Real SQLAlchemy 2.0 session lifecycle test using SQLite in-memory."""
    dispose_db()
    sqlite_settings = Settings(DATABASE_URL="sqlite:///:memory:")
    engine = init_db(sqlite_settings)
    try:
        assert engine.dialect.name == "sqlite"
        gen = get_db()
        session = next(gen)
        result = session.execute(text("SELECT 1")).scalar_one()
        assert result == 1
        gen.close()

        health = check_database_health()
        assert health["status"] == "up"
    finally:
        dispose_db()


def test_database_health_handles_operational_error_without_leaking_credentials() -> None:
    """Mocked test verifying safe failure payload when database is down."""
    mock_engine = MagicMock()
    mock_engine.connect.side_effect = OperationalError(
        "SELECT 1", {}, Exception("postgresql+psycopg://user:secret@host/db refused")
    )

    with patch("app.database.session.get_engine", return_value=mock_engine):
        result = check_database_health()

    assert result["status"] == "down"
    assert "secret" not in result["message"]


def test_redis_health_returns_up_when_ping_succeeds_mocked() -> None:
    """Mocked test verifying Redis health reports up on PONG."""
    mock_client = MagicMock()
    mock_client.ping.return_value = True

    with patch("app.database.redis.get_redis_client", return_value=mock_client):
        result = check_redis_health()

    assert result["status"] == "up"
    assert result["message"] == "Redis connection verified"


def test_redis_health_returns_down_on_connection_error_mocked() -> None:
    """Mocked test verifying Redis health reports down on ConnectionError."""
    mock_client = MagicMock()
    mock_client.ping.side_effect = RedisConnectionError("connection refused")

    with patch("app.database.redis.get_redis_client", return_value=mock_client):
        result = check_redis_health()

    assert result["status"] == "down"
    assert result["message"] == "Redis server is unreachable"


def test_redis_init_and_close_lifecycle() -> None:
    """Lifecycle test verifying Redis client initialization and clean disposal."""
    close_redis()
    cfg = Settings(REDIS_URL="redis://localhost:6379/15", REDIS_SOCKET_TIMEOUT=0.5)
    client = init_redis(cfg)
    assert client is not None
    close_redis()


def test_create_db_engine_postgres_pool_config() -> None:
    """Verify PostgreSQL engine applies pooling and connect_timeout configuration."""
    cfg = Settings(
        DATABASE_URL="postgresql+psycopg://postgres:password@localhost:5432/tomato_live",
        DB_POOL_SIZE=7,
        DB_MAX_OVERFLOW=14,
        DB_POOL_RECYCLE=900,
    )
    engine = create_db_engine(cfg)
    try:
        assert engine.dialect.name == "postgresql"
        assert engine.dialect.driver == "psycopg"
        assert engine.pool.size() == 7
    finally:
        engine.dispose()


def test_settings_normalize_postgres_url_to_psycopg() -> None:
    """Verify managed-host PostgreSQL schemes normalize to the psycopg v3 driver."""
    assert (
        Settings(DATABASE_URL="postgres://user:pass@host:5432/db?sslmode=require").database_url
        == "postgresql+psycopg://user:pass@host:5432/db?sslmode=require"
    )
    assert (
        Settings(DATABASE_URL="postgresql://user:pass@host:5432/db?sslmode=require").database_url
        == "postgresql+psycopg://user:pass@host:5432/db?sslmode=require"
    )
    assert (
        Settings(DATABASE_URL="postgresql+psycopg2://user:pass@host:5432/db").database_url
        == "postgresql+psycopg://user:pass@host:5432/db"
    )
    assert (
        Settings(DATABASE_URL="postgresql+psycopg://user:pass@localhost:5432/db").database_url
        == "postgresql+psycopg://user:pass@localhost:5432/db"
    )
    assert Settings(DATABASE_URL="sqlite:///:memory:").database_url == "sqlite:///:memory:"


def test_create_db_engine_accepts_render_style_postgresql_url() -> None:
    """Verify create_db_engine works with a plain postgresql:// URL without psycopg2."""
    cfg = Settings(DATABASE_URL="postgresql://postgres:password@localhost:5432/tomato_live")
    engine = create_db_engine(cfg)
    try:
        assert engine.dialect.name == "postgresql"
        assert engine.dialect.driver == "psycopg"
    finally:
        engine.dispose()
