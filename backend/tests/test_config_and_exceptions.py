"""Tests for configuration loading and standardized exception handling."""

from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.config.settings import Settings
from app.core.exceptions import AppException
from app.main import create_app


def test_settings_parse_cors_origins_csv() -> None:
    cfg = Settings(CORS_ORIGINS="http://localhost:5173/, https://example.com/ , http://localhost:5173")
    assert cfg.cors_origins == ["http://localhost:5173", "https://example.com"]


def test_settings_parse_cors_origins_list() -> None:
    cfg = Settings(CORS_ORIGINS=["http://localhost:5173/", "http://localhost:3000"])
    assert cfg.cors_origins == ["http://localhost:5173", "http://localhost:3000"]


def test_settings_default_cors_origins_include_vercel_and_localhost() -> None:
    cfg = Settings(_env_file=None)
    assert "http://localhost:5173" in cfg.cors_origins
    assert "https://tomato-live-5mq9yjn6k-harsh-project1.vercel.app" in cfg.cors_origins


def test_create_app_rejects_wildcard_cors_with_credentials() -> None:
    import pytest

    for bad_origins in ("*", "https://tomato-live-5mq9yjn6k-harsh-project1.vercel.app, *"):
        cfg = Settings(
            ENVIRONMENT="test",
            CORS_ORIGINS=bad_origins,
            RIDER_PRESENCE_SWEEPER_ENABLED=False,
        )
        with pytest.raises(ValueError, match="wildcard"):
            create_app(settings=cfg)


def test_cors_allows_configured_origins_and_blocks_disallowed_origin() -> None:
    vercel_origin = "https://tomato-live-5mq9yjn6k-harsh-project1.vercel.app"
    cfg = Settings(
        ENVIRONMENT="test",
        CORS_ORIGINS=f"http://localhost:5173/, {vercel_origin}/",
        RIDER_PRESENCE_SWEEPER_ENABLED=False,
    )
    app = create_app(settings=cfg)
    with TestClient(app, raise_server_exceptions=False) as local_client:
        for allowed_origin in (vercel_origin, "http://localhost:5173"):
            response = local_client.get("/health", headers={"Origin": allowed_origin})
            assert response.status_code == 200
            assert response.headers.get("access-control-allow-origin") == allowed_origin
            assert response.headers.get("access-control-allow-credentials") == "true"

        disallowed = local_client.get("/health", headers={"Origin": "https://evil.example.com"})
        assert disallowed.status_code == 200
        assert "access-control-allow-origin" not in disallowed.headers


def test_cors_credentialed_preflight_allows_required_and_blocks_disallowed() -> None:
    vercel_origin = "https://tomato-live-5mq9yjn6k-harsh-project1.vercel.app"
    cfg = Settings(
        ENVIRONMENT="test",
        CORS_ORIGINS=f"http://localhost:5173, {vercel_origin}",
        RIDER_PRESENCE_SWEEPER_ENABLED=False,
    )
    app = create_app(settings=cfg)
    with TestClient(app, raise_server_exceptions=False) as local_client:
        preflight_ok = local_client.options(
            "/api/orders",
            headers={
                "Origin": vercel_origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization, Content-Type, X-Request-ID, Idempotency-Key",
            },
        )
        assert preflight_ok.status_code == 200
        assert preflight_ok.headers.get("access-control-allow-origin") == vercel_origin
        assert preflight_ok.headers.get("access-control-allow-credentials") == "true"
        allow_headers = {
            h.strip().lower()
            for h in preflight_ok.headers.get("access-control-allow-headers", "").split(",")
        }
        assert {"authorization", "content-type", "x-request-id", "idempotency-key"}.issubset(
            allow_headers
        )
        allow_methods = {
            m.strip().upper()
            for m in preflight_ok.headers.get("access-control-allow-methods", "").split(",")
        }
        assert {"GET", "POST", "PATCH", "OPTIONS"} == allow_methods

        preflight_bad_origin = local_client.options(
            "/api/orders",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        assert preflight_bad_origin.status_code == 400
        assert "access-control-allow-origin" not in preflight_bad_origin.headers

        preflight_bad_method = local_client.options(
            "/api/orders",
            headers={
                "Origin": vercel_origin,
                "Access-Control-Request-Method": "DELETE",
            },
        )
        assert preflight_bad_method.status_code == 400

        preflight_bad_header = local_client.options(
            "/api/orders",
            headers={
                "Origin": vercel_origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-Disallowed-Header",
            },
        )
        assert preflight_bad_header.status_code == 400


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
