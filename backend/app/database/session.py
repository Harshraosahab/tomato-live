"""PostgreSQL engine, connection pool, and session lifecycle management."""

import time
from collections.abc import Generator
from typing import Any

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.config.settings import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def create_db_engine(settings: Settings) -> Engine:
    """Create a configured SQLAlchemy 2.0 engine with connection pooling."""
    connect_args: dict[str, Any] = {}
    if settings.database_url.startswith("postgresql"):
        connect_args["connect_timeout"] = settings.db_connect_timeout

    engine_kwargs: dict[str, Any] = {
        "pool_pre_ping": True,
        "pool_recycle": settings.db_pool_recycle,
        "echo": False,
        "connect_args": connect_args,
    }

    if not settings.database_url.startswith("sqlite"):
        engine_kwargs["pool_size"] = settings.db_pool_size
        engine_kwargs["max_overflow"] = settings.db_max_overflow

    return create_engine(settings.database_url, **engine_kwargs)


def init_db(settings: Settings | None = None) -> Engine:
    """Initialize global SQLAlchemy engine and session factory."""
    global _engine, _session_factory

    if _engine is None:
        cfg = settings or get_settings()
        _engine = create_db_engine(cfg)
        _session_factory = sessionmaker(
            bind=_engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )
        logger.info("Database engine initialized", extra={"dialect": _engine.dialect.name})

    return _engine


def get_engine() -> Engine:
    """Return the initialized SQLAlchemy engine, initializing lazily if needed."""
    if _engine is None:
        return init_db()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return the initialized session factory."""
    if _session_factory is None:
        init_db()
    assert _session_factory is not None
    return _session_factory


def dispose_db() -> None:
    """Dispose the global SQLAlchemy engine and release pooled connections."""
    global _engine, _session_factory

    if _engine is not None:
        _engine.dispose()
        logger.info("Database engine disposed")
    _engine = None
    _session_factory = None


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a managed database session."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def check_database_health() -> dict[str, Any]:
    """Verify actual PostgreSQL connectivity by executing SELECT 1."""
    start = time.perf_counter()
    try:
        engine = get_engine()
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return {
            "status": "up",
            "latency_ms": latency_ms,
            "message": "PostgreSQL connection verified",
        }
    except SQLAlchemyError as exc:
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        logger.warning(
            "Database readiness check failed",
            extra={"error_type": type(exc).__name__, "latency_ms": latency_ms},
        )
        return {
            "status": "down",
            "latency_ms": latency_ms,
            "message": "PostgreSQL database is unreachable",
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        logger.warning(
            "Unexpected error during database readiness check",
            extra={"error_type": type(exc).__name__, "latency_ms": latency_ms},
        )
        return {
            "status": "down",
            "latency_ms": latency_ms,
            "message": "PostgreSQL readiness check failed",
        }
