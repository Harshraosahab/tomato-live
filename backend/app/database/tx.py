"""Database transaction helpers for PostgreSQL row-level locking and safe bounded retries."""

from collections.abc import Callable
from typing import TypeVar

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.logging import get_logger

logger = get_logger(__name__)

T = TypeVar("T")

# PostgreSQL SQLSTATE codes eligible for safe bounded retry after rollback.
RETRYABLE_PG_CODES = frozenset({"40P01", "40001"})  # deadlock_detected, serialization_failure


def is_postgresql(db: Session) -> bool:
    """Return True when the session is bound to PostgreSQL."""
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def is_retryable_pg_error(exc: OperationalError) -> bool:
    """Detect transient PostgreSQL deadlock or serialization failures."""
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate in RETRYABLE_PG_CODES:
        return True
    msg = str(exc).lower()
    return "deadlock detected" in msg or "could not serialize access" in msg


def run_with_tx_retry(
    db: Session,
    fn: Callable[[], T],
    *,
    operation_name: str,
    max_retries: int = 2,
) -> T:
    """Execute a transactional callable with bounded retry on deadlock/serialization failure.

    Only call with operations that execute a single atomic DB transaction (no external
    Redis/network side effects inside `fn`). Rolls back before retrying and never swallows
    non-retryable database exceptions.
    """
    attempt = 0
    while True:
        try:
            return fn()
        except OperationalError as exc:
            db.rollback()
            if not is_retryable_pg_error(exc) or attempt >= max_retries:
                raise
            attempt += 1
            logger.warning(
                "Retrying transaction after retryable PostgreSQL error",
                extra={
                    "operation": operation_name,
                    "attempt": attempt,
                    "max_retries": max_retries,
                    "error_type": type(exc).__name__,
                },
            )
