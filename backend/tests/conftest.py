"""Shared pytest fixtures for Tomato Live backend tests."""

from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient

from app.config.settings import Settings
from app.main import create_app


@pytest.fixture
def test_settings() -> Settings:
    """Provide isolated test settings without relying on a local .env file."""
    return Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="test",
        DEBUG=False,
        DATABASE_URL="postgresql+psycopg://postgres:password@localhost:5432/tomato_live_test",
        REDIS_URL="redis://localhost:6379/15",
        CORS_ORIGINS="http://localhost:5173,http://127.0.0.1:5173",
        DB_CONNECT_TIMEOUT=1,
        REDIS_SOCKET_TIMEOUT=0.5,
    )


@pytest.fixture
def client(test_settings: Settings) -> Generator[TestClient, None, None]:
    """Yield a FastAPI TestClient running full startup/shutdown lifecycle."""
    app = create_app(settings=test_settings)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
