"""Tests for configuration loading and standardized exception handling."""

from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.config.settings import Settings
from app.core.exceptions import AppException
from app.main import create_app


def test_settings_parse_cors_origins_csv() -> None:
    cfg = Settings(CORS_ORIGINS="http://localhost:5173, https://example.com ")
    assert cfg.cors_origins == ["http://localhost:5173", "https://example.com"]


def test_settings_parse_cors_origins_list() -> None:
    cfg = Settings(CORS_ORIGINS=["http://localhost:5173", "http://localhost:3000"])
    assert cfg.cors_origins == ["http://localhost:5173", "http://localhost:3000"]


def test_settings_environment_property() -> None:
    assert Settings(ENVIRONMENT="production").is_production is True
    assert Settings(ENVIRONMENT="development").is_production is False


def test_not_found_uses_standard_error_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404

    body = response.json()
    assert body["success"] is False
    assert body["error"]["code"] == "NOT_FOUND"
    assert isinstance(body["error"]["message"], str)
    assert isinstance(body["error"]["details"], list)


def test_validation_error_uses_standard_error_envelope(test_settings: Settings) -> None:
    app = create_app(settings=test_settings)
    router = APIRouter()

    class SamplePayload(BaseModel):
        count: int

    @router.post("/_test/validate")
    def validate_endpoint(payload: SamplePayload) -> dict[str, int]:
        return {"count": payload.count}

    app.include_router(router)
    with TestClient(app, raise_server_exceptions=False) as local_client:
        response = local_client.post("/_test/validate", json={"count": "not-an-int"})

    assert response.status_code == 422
    body = response.json()
    assert body["success"] is False
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["message"] == "Request validation failed"
    assert len(body["error"]["details"]) == 1
    assert body["error"]["details"][0]["field"] == "count"


def test_app_exception_uses_standard_error_envelope(test_settings: Settings) -> None:
    app = create_app(settings=test_settings)
    router = APIRouter()

    @router.get("/_test/app-error")
    def app_error_endpoint() -> None:
        raise AppException(message="Sample domain error", code="SAMPLE_ERROR", status_code=409)

    app.include_router(router)
    with TestClient(app, raise_server_exceptions=False) as local_client:
        response = local_client.get("/_test/app-error")

    assert response.status_code == 409
    assert response.json() == {
        "success": False,
        "error": {
            "code": "SAMPLE_ERROR",
            "message": "Sample domain error",
            "details": [],
        },
    }


def test_unhandled_exception_does_not_leak_internals(test_settings: Settings) -> None:
    app = create_app(settings=test_settings)
    router = APIRouter()

    @router.get("/_test/boom")
    def boom_endpoint() -> None:
        raise RuntimeError("super_secret_password_value")

    app.include_router(router)
    with TestClient(app, raise_server_exceptions=False) as local_client:
        response = local_client.get("/_test/boom")

    assert response.status_code == 500
    body = response.json()
    assert body["success"] is False
    assert body["error"]["code"] == "INTERNAL_SERVER_ERROR"
    assert "super_secret_password_value" not in response.text
    assert "Traceback" not in response.text
