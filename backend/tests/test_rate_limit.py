"""Comprehensive Part 13 tests: atomic Redis Lua rate limiting, policies, trusted proxy, fail-open/closed, and live Memurai."""

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from starlette.requests import Request

from app.config.settings import Settings, get_settings
from app.core.security import create_access_token
from app.database.redis import get_redis
from app.main import create_app
from app.models.enums import UserRole
from app.services.rate_limit_service import (
    RateLimitPolicy,
    build_rate_limit_key,
    check_rate_limit,
    extract_client_ip,
    resolve_policy,
)


class FakeEvalRedis:
    """Thread-safe fake supporting Redis Lua eval semantics used by rate_limit_service."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.counts: dict[str, int] = {}
        self.ttls: dict[str, int] = {}
        self.fail = False

    def eval(self, script: str, numkeys: int, key: str, window_seconds: int):
        del script, numkeys
        if self.fail:
            raise RedisConnectionError("Simulated Redis outage")
        with self._lock:
            current = self.counts.get(key, 0) + 1
            self.counts[key] = current
            if current == 1:
                self.ttls[key] = int(window_seconds)
            return [current, self.ttls[key]]


def _make_request(client_host: str = "127.0.0.1", headers: dict[str, str] | None = None) -> Request:
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": raw_headers,
        "client": (client_host, 12345),
    }
    return Request(scope)


def _settings(**overrides) -> Settings:
    base = {
        "APP_NAME": "Tomato Live",
        "ENVIRONMENT": "test",
        "DEBUG": False,
        "JWT_SECRET_KEY": "part13-test-only-jwt-secret-key-with-sufficient-entropy",
        "JWT_ALGORITHM": "HS256",
        "RATE_LIMIT_ENABLED": True,
        "RATE_LIMIT_REDIS_FAIL_OPEN": True,
        "RATE_LIMIT_TRUST_PROXY_HEADERS": False,
        "RATE_LIMIT_LOGIN_PER_MIN": 2,
        "RATE_LIMIT_REGISTER_PER_HOUR": 2,
        "RATE_LIMIT_PAYMENT_INIT_PER_MIN": 2,
        "RATE_LIMIT_PAYMENT_WEBHOOK_PER_MIN": 120,
        "RATE_LIMIT_SUPPORT_PER_MIN": 2,
        "RATE_LIMIT_ORDER_CREATE_PER_MIN": 2,
        "RATE_LIMIT_RIDER_LOCATION_PER_MIN": 3,
        "RATE_LIMIT_GENERAL_AUTH_PER_MIN": 3,
        "RATE_LIMIT_GENERAL_ANON_PER_MIN": 2,
    }
    base.update(overrides)
    return Settings(**base)


def test_atomic_counter_remaining_reset_and_hashed_keys() -> None:
    redis = FakeEvalRedis()
    cfg = _settings()
    policy = RateLimitPolicy("login", limit=2, window_seconds=60, scope="ip")

    key, reset_at = build_rate_limit_key(policy=policy, raw_identity="ip:203.0.113.10", now_ts=1700000000)
    # Raw IP / PII must NEVER appear in Redis key
    assert "203.0.113.10" not in key
    assert key.startswith("ratelimit:login:")
    assert reset_at > 1700000000

    d1 = check_rate_limit(redis, policy=policy, raw_identity="ip:203.0.113.10", settings=cfg, now_ts=1700000000)
    assert d1.allowed is True and d1.remaining == 1 and d1.retry_after == 0

    d2 = check_rate_limit(redis, policy=policy, raw_identity="ip:203.0.113.10", settings=cfg, now_ts=1700000000)
    assert d2.allowed is True and d2.remaining == 0

    d3 = check_rate_limit(redis, policy=policy, raw_identity="ip:203.0.113.10", settings=cfg, now_ts=1700000000)
    assert d3.allowed is False and d3.remaining == 0 and d3.retry_after == 60

    # Separate identity is completely isolated
    d_other = check_rate_limit(redis, policy=policy, raw_identity="ip:198.51.100.7", settings=cfg, now_ts=1700000000)
    assert d_other.allowed is True and d_other.remaining == 1

    # Next time window resets quota cleanly
    d_next = check_rate_limit(redis, policy=policy, raw_identity="ip:203.0.113.10", settings=cfg, now_ts=1700000065)
    assert d_next.allowed is True and d_next.remaining == 1


def test_proxy_headers_ignored_unless_trusted_and_malformed_rejected() -> None:
    untrusted_cfg = _settings(RATE_LIMIT_TRUST_PROXY_HEADERS=False)
    trusted_cfg = _settings(RATE_LIMIT_TRUST_PROXY_HEADERS=True)

    spoofed = _make_request("10.0.0.5", {"X-Forwarded-For": "1.2.3.4", "X-Real-IP": "5.6.7.8"})
    assert extract_client_ip(spoofed, untrusted_cfg) == "10.0.0.5"
    assert extract_client_ip(spoofed, trusted_cfg) == "1.2.3.4"

    malformed = _make_request("10.0.0.5", {"X-Forwarded-For": "not-an-ip", "X-Real-IP": "garbage"})
    assert extract_client_ip(malformed, trusted_cfg) == "10.0.0.5"


def test_policy_resolution_specific_before_general_and_exemptions() -> None:
    cfg = _settings()
    assert resolve_policy("GET", "/health", has_auth=False, settings=cfg) is None
    assert resolve_policy("GET", "/health/ready", has_auth=False, settings=cfg) is None
    assert resolve_policy("OPTIONS", "/api/orders", has_auth=False, settings=cfg) is None
    assert resolve_policy("POST", "/api/auth/login", has_auth=False, settings=cfg).name == "login"
    assert resolve_policy("POST", "/api/auth/register", has_auth=False, settings=cfg).name == "register"
    assert resolve_policy("POST", "/api/payments/initiate", has_auth=True, settings=cfg).name == "payment_initiate"
    assert resolve_policy("POST", "/api/payments/webhook", has_auth=False, settings=cfg).name == "payment_webhook"
    assert resolve_policy("POST", "/api/support/ask", has_auth=True, settings=cfg).name == "support_ask"
    assert resolve_policy("POST", "/api/orders", has_auth=True, settings=cfg).name == "order_create"
    assert resolve_policy("POST", f"/api/riders/{uuid.uuid4()}/location", has_auth=True, settings=cfg).name == "rider_location"
    assert resolve_policy("GET", "/api/orders", has_auth=True, settings=cfg).name == "general_auth"
    assert resolve_policy("GET", "/api/restaurants", has_auth=False, settings=cfg).name == "general_anon"


def test_http_429_headers_envelope_user_isolation_and_redis_fail_modes() -> None:
    redis = FakeEvalRedis()
    cfg = _settings()
    app = create_app(settings=cfg)
    app.dependency_overrides[get_redis] = lambda: redis
    client = TestClient(app)

    # Health check exempt
    assert client.get("/health").status_code == 200

    # Login limited per IP (2/min) with standard error envelope + headers + X-Request-ID
    r1 = client.post("/api/auth/login", json={"email": "a@example.com", "password": "wrong"})
    assert r1.headers["X-RateLimit-Limit"] == "2"
    assert r1.headers["X-RateLimit-Remaining"] == "1"
    r2 = client.post("/api/auth/login", json={"email": "a@example.com", "password": "wrong"})
    assert r2.headers["X-RateLimit-Remaining"] == "0"
    r3 = client.post("/api/auth/login", json={"email": "a@example.com", "password": "wrong"})
    assert r3.status_code == 429
    assert r3.json()["success"] is False
    assert r3.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(r3.headers["Retry-After"]) >= 1
    assert r3.headers["X-Request-ID"]

    # Changing X-Forwarded-For does NOT bypass limit when untrusted
    r_spoof = client.post(
        "/api/auth/login",
        json={"email": "b@example.com", "password": "wrong"},
        headers={"X-Forwarded-For": "203.0.113.99"},
    )
    assert r_spoof.status_code == 429

    # Registration limit enforced separately (no cross-endpoint interference)
    assert client.post("/api/auth/register", json={}).status_code == 422
    assert client.post("/api/auth/register", json={}).status_code == 422
    assert client.post("/api/auth/register", json={}).status_code == 429

    # Authenticated user isolation across route-specific endpoint (/api/orders)
    tok1, _ = create_access_token(uuid.uuid4(), UserRole.CUSTOMER, cfg)
    tok2, _ = create_access_token(uuid.uuid4(), UserRole.CUSTOMER, cfg)
    h1 = {"Authorization": f"Bearer {tok1}"}
    h2 = {"Authorization": f"Bearer {tok2}"}
    assert client.post("/api/orders", json={}, headers=h1).status_code in (400, 401, 422)
    assert client.post("/api/orders", json={}, headers=h1).status_code in (400, 401, 422)
    assert client.post("/api/orders", json={}, headers=h1).status_code == 429
    # User 2 is NOT affected by User 1 hitting quota
    assert client.post("/api/orders", json={}, headers=h2).status_code != 429

    # Fail-open mode allows requests when Redis fails
    redis.fail = True
    r_open = client.get("/api/restaurants")
    assert r_open.status_code != 429 and r_open.status_code != 500

    # Fail-closed mode returns safe HTTP 503 when Redis fails
    closed_cfg = _settings(RATE_LIMIT_REDIS_FAIL_OPEN=False)
    closed_app = create_app(settings=closed_cfg)
    closed_app.dependency_overrides[get_redis] = lambda: redis
    closed_client = TestClient(closed_app)
    r_closed = closed_client.get("/api/restaurants")
    assert r_closed.status_code == 503
    assert r_closed.json()["error"]["code"] == "SERVICE_UNAVAILABLE"

    # Recovery works automatically once Redis is back
    redis.fail = False
    r_rec = closed_client.get("/api/restaurants")
    assert r_rec.status_code != 503


@pytest.mark.integration
def test_live_memurai_atomic_concurrent_rate_limiting_and_ttl() -> None:
    """Verify real Memurai executes Lua atomically under concurrent bursts with TTL cleanup."""
    base = get_settings()
    try:
        redis = Redis.from_url(base.redis_url, decode_responses=True, socket_connect_timeout=1.5, socket_timeout=2.0)
        redis.ping()
    except Exception as exc:
        pytest.skip(f"Live Memurai/Redis unavailable: {type(exc).__name__}")

    cfg = _settings(RATE_LIMIT_ENABLED=True)
    policy = RateLimitPolicy(f"live_{uuid.uuid4().hex[:6]}", limit=5, window_seconds=10, scope="ip")
    identity = f"ip:live-test-{uuid.uuid4().hex[:8]}"
    fixed_ts = time.time()
    key, _ = build_rate_limit_key(policy=policy, raw_identity=identity, now_ts=fixed_ts)

    try:
        barrier = threading.Barrier(12)

        def _hit(_i: int) -> bool:
            barrier.wait(timeout=5)
            return check_rate_limit(redis, policy=policy, raw_identity=identity, settings=cfg, now_ts=fixed_ts).allowed

        with ThreadPoolExecutor(max_workers=12) as pool:
            outcomes = list(pool.map(_hit, range(12)))

        # Exactly 5 requests allowed atomically out of 12 concurrent requests
        assert sum(1 for ok in outcomes if ok) == 5
        assert sum(1 for ok in outcomes if not ok) == 7

        ttl = redis.ttl(key)
        assert 1 <= ttl <= 10
    finally:
        redis.delete(key)
        redis.close()
