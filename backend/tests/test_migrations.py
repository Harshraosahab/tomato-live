"""Tests for Alembic migration script discovery and PostgreSQL DDL generation."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _alembic_config(db_url: str | None = None) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    if db_url:
        cfg.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))
    return cfg


def test_alembic_single_head_revision_exists() -> None:
    cfg = _alembic_config()
    scripts = ScriptDirectory.from_config(cfg)
    heads = scripts.get_heads()
    assert heads == ["0005_dispatch_batches"]


def test_alembic_offline_postgresql_sql_generation() -> None:
    """Verify migration compiles valid PostgreSQL DDL for all 13 tables and enums."""
    import io
    from contextlib import redirect_stdout

    cfg = _alembic_config("postgresql+psycopg://postgres:dummy@localhost:5432/tomato_live")
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        command.upgrade(cfg, "head", sql=True)
    ddl = buffer.getvalue()

    for enum_name in (
        "user_role_enum",
        "order_status_enum",
        "payment_status_enum",
        "rider_availability_enum",
        "dispatch_offer_status_enum",
        "outbox_event_status_enum",
    ):
        assert f"CREATE TYPE {enum_name} AS ENUM" in ddl

    for table in (
        "users",
        "restaurants",
        "rider_profiles",
        "menu_items",
        "orders",
        "order_items",
        "payments",
        "order_status_history",
        "rider_locations",
        "dispatch_offers",
        "dispatch_outbox_events",
        "idempotency_records",
        "webhook_events",
        "support_conversations",
        "support_messages",
        "dispatch_batches",
        "dispatch_batch_orders",
    ):
        assert f"CREATE TABLE {table}" in ddl

    assert "JSONB" in ddl
    assert "NUMERIC(12, 2)" in ddl
    assert "TIMESTAMP WITH TIME ZONE" in ddl


def test_alembic_upgrade_and_downgrade_cycle_on_temp_sqlite(tmp_path: Path, monkeypatch) -> None:
    """Verify full upgrade -> inspect -> downgrade cycle without touching production DB."""
    db_file = tmp_path / "migration_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)

    from app.config.settings import get_settings

    get_settings.cache_clear()
    try:
        cfg = _alembic_config(db_url)
        command.upgrade(cfg, "head")

        engine = create_engine(db_url)
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert len(tables - {"alembic_version"}) == 17
        engine.dispose()

        command.downgrade(cfg, "base")

        engine = create_engine(db_url)
        inspector = inspect(engine)
        assert set(inspector.get_table_names()) - {"alembic_version"} == set()
        engine.dispose()
    finally:
        get_settings.cache_clear()


def test_alembic_offline_accepts_render_postgres_url_with_special_chars(monkeypatch) -> None:
    """Verify Alembic reads, normalizes, and uses special-char Render URLs without logging secrets."""
    import io
    from contextlib import redirect_stdout

    from app.config.settings import get_settings

    raw_url = "postgres://render_user:p%40ss%23%(var)s%%25@db.example.internal:5432/tomato?sslmode=require"
    monkeypatch.setenv("DATABASE_URL", raw_url)
    get_settings.cache_clear()
    try:
        cfg = _alembic_config()
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            command.upgrade(cfg, "head", sql=True)
        ddl = buffer.getvalue()
        assert "CREATE TABLE users" in ddl
        assert "p%40ss" not in ddl
        assert "render_user" not in ddl
    finally:
        get_settings.cache_clear()


def test_alembic_offline_accepts_quoted_uppercase_postgresql_url(monkeypatch) -> None:
    """Verify Alembic strips surrounding quotes and normalizes uppercase PostgreSQL schemes."""
    import io
    from contextlib import redirect_stdout

    from app.config.settings import get_settings

    monkeypatch.setenv("DATABASE_URL", '"POSTGRESQL://render_user:secret@db.example.internal:5432/tomato"')
    get_settings.cache_clear()
    try:
        cfg = _alembic_config()
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            command.upgrade(cfg, "head", sql=True)
        ddl = buffer.getvalue()
        assert "CREATE TABLE users" in ddl
        assert "secret" not in ddl
    finally:
        get_settings.cache_clear()


def test_alembic_online_uses_direct_create_engine_with_normalized_url(monkeypatch) -> None:
    """Verify online migrations bypass ConfigParser and pass the normalized psycopg URL directly."""
    from unittest.mock import MagicMock, patch

    from sqlalchemy import pool

    from app.config.settings import get_settings

    raw_url = "postgresql://render_user:p%40ss%25%23word@db.example.internal:5432/tomato?sslmode=require"
    expected_url = "postgresql+psycopg://render_user:p%40ss%25%23word@db.example.internal:5432/tomato?sslmode=require"
    monkeypatch.setenv("DATABASE_URL", raw_url)
    get_settings.cache_clear()

    mock_engine = MagicMock()
    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn

    try:
        cfg = _alembic_config()
        with patch("sqlalchemy.create_engine", return_value=mock_engine) as mock_create_engine:
            with patch("alembic.context.configure"), patch("alembic.context.begin_transaction"), patch(
                "alembic.context.run_migrations"
            ):
                command.upgrade(cfg, "head")

        mock_create_engine.assert_called_once_with(expected_url, poolclass=pool.NullPool)
    finally:
        get_settings.cache_clear()


def test_alembic_raises_clear_error_when_database_url_empty(monkeypatch) -> None:
    """Verify empty DATABASE_URL fails loudly without leaking credentials or opaque parse errors."""
    import pytest

    from app.config.settings import get_settings

    monkeypatch.setenv("DATABASE_URL", "   ")
    get_settings.cache_clear()
    try:
        cfg = _alembic_config()
        with pytest.raises(RuntimeError, match="DATABASE_URL is not configured or is empty"):
            command.upgrade(cfg, "head", sql=True)
    finally:
        get_settings.cache_clear()
