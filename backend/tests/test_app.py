"""Tests for application startup, root, liveness, readiness, and OpenAPI docs."""

from unittest.mock import patch

from fastapi.testclient import TestClient


def test_root_endpoint_returns_app_info(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200

    body = response.json()
    assert body["name"] == "Tomato Live"
    assert body["environment"] == "test"
    assert body["api_prefix"] == "/api/v1"
    assert body["docs_url"] == "/docs"
    assert "X-Request-ID" in response.headers


def test_v1_info_endpoint(client: TestClient) -> None:
    response = client.get("/api/v1/")
    assert response.status_code == 200
    assert response.json()["name"] == "Tomato Live"


def test_health_endpoint_returns_alive(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200

    body = response.json()
    assert body["status"] == "alive"
    assert body["service"] == "Tomato Live"
    assert "timestamp" in body


def test_v1_health_endpoint_returns_alive(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "alive"


def test_docs_and_openapi_exposed(client: TestClient) -> None:
    docs_response = client.get("/docs")
    assert docs_response.status_code == 200

    schema_response = client.get("/openapi.json")
    assert schema_response.status_code == 200
    paths = schema_response.json()["paths"]
    assert "/" in paths
    assert "/health" in paths
    assert "/health/ready" in paths
    assert "/api/v1/health" in paths
    assert "/api/v1/health/ready" in paths


def test_readiness_returns_200_when_dependencies_mocked_up(client: TestClient) -> None:
    """Mocked unit test: verifies readiness contract when both dependencies succeed."""
    up_pg = {"status": "up", "latency_ms": 1.2, "message": "PostgreSQL connection verified"}
    up_redis = {"status": "up", "latency_ms": 0.4, "message": "Redis connection verified"}

    with (
        patch("app.services.health_service.check_database_health", return_value=up_pg),
        patch("app.services.health_service.check_redis_health", return_value=up_redis),
    ):
        response = client.get("/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["dependencies"]["postgresql"]["status"] == "up"
    assert body["dependencies"]["redis"]["status"] == "up"


def test_readiness_returns_503_when_postgresql_down(client: TestClient) -> None:
    """Mocked unit test: verifies readiness fails when PostgreSQL is unavailable."""
    down_pg = {"status": "down", "latency_ms": 5.0, "message": "PostgreSQL database is unreachable"}
    up_redis = {"status": "up", "latency_ms": 0.4, "message": "Redis connection verified"}

    with (
        patch("app.services.health_service.check_database_health", return_value=down_pg),
        patch("app.services.health_service.check_redis_health", return_value=up_redis),
    ):
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["dependencies"]["postgresql"]["status"] == "down"
    assert body["dependencies"]["redis"]["status"] == "up"


def test_readiness_returns_503_when_redis_down(client: TestClient) -> None:
    """Mocked unit test: verifies readiness fails when Redis is unavailable."""
    up_pg = {"status": "up", "latency_ms": 1.1, "message": "PostgreSQL connection verified"}
    down_redis = {"status": "down", "latency_ms": 4.2, "message": "Redis server is unreachable"}

    with (
        patch("app.services.health_service.check_database_health", return_value=up_pg),
        patch("app.services.health_service.check_redis_health", return_value=down_redis),
    ):
        response = client.get("/health/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["dependencies"]["redis"]["status"] == "down"
