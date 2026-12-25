"""Centralized atomic Redis rate-limiting service (Part 13).

Atomicity & Privacy:
- Uses a single Redis Lua script executing `INCR`, conditional `EXPIRE`, and `TTL`
  atomically inside Redis/Memurai (eliminates GET/INCR race conditions across workers).
- Keys follow `ratelimit:<policy>:<sha256_prefix>:<window_bucket>`. Passwords, JWTs,
  emails, and raw IP addresses are NEVER stored in Redis keys.
- Completely isolated under the `ratelimit:` prefix (zero collision with dispatch, GEO,
  or tracking keys).
"""

import hashlib
import ipaddress
import math
import re
import time
from dataclasses import dataclass
from typing import Any

from redis import Redis
from redis.exceptions import RedisError
from starlette.requests import Request

from app.config.settings import Settings
from app.core.exceptions import UnauthorizedError
from app.core.logging import get_logger
from app.core.security import decode_access_token

logger = get_logger(__name__)

# Atomic fixed-window counter with guaranteed TTL.
RATE_LIMIT_LUA_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
if ttl < 0 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
    ttl = tonumber(ARGV[1])
end
return {current, ttl}
"""

_RIDER_LOCATION_PATH_RE = re.compile(r"^/api/riders/[^/]+/location$")
_EXEMPT_PATHS = frozenset(
    {
        "/health",
        "/health/ready",
        "/api/v1/health",
        "/api/v1/health/ready",
        "/docs",
        "/redoc",
        "/openapi.json",
    }
)
_REDIS_WARN_INTERVAL_SECONDS = 30.0
_last_redis_warn_monotonic: float = 0.0


@dataclass(frozen=True)
class RateLimitPolicy:
    name: str
    limit: int
    window_seconds: int
    scope: str  # "ip" | "user_or_ip"


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    policy_name: str
    limit: int
    remaining: int
    reset_at: int
    retry_after: int
    redis_unavailable: bool = False


def _hash_identity(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _is_valid_ip(candidate: str) -> bool:
    try:
        ipaddress.ip_address(candidate.strip())
        return True
    except ValueError:
        return False


def extract_client_ip(request: Request, settings: Settings) -> str:
    """Resolve client IP safely; ignores proxy headers unless explicitly trusted."""
    direct_host = (request.client.host if request.client else "") or "unknown"
    if settings.rate_limit_trust_proxy_headers:
        xff = request.headers.get("X-Forwarded-For", "")
        if xff:
            first = xff.split(",", 1)[0].strip()
            if _is_valid_ip(first):
                return first
        real_ip = request.headers.get("X-Real-IP", "").strip()
        if real_ip and _is_valid_ip(real_ip):
            return real_ip
    return direct_host


def resolve_authenticated_identity(request: Request, settings: Settings) -> str | None:
    """Return `user:<id>:<role>` when a valid signed JWT is present, else `None`."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return None
    token = auth_header[7:].strip()
    if not token:
        return None
    try:
        payload = decode_access_token(token, settings)
        sub = str(payload.get("sub") or "").strip()
        role = str(payload.get("role") or "unknown").strip().lower()
        if not sub:
            return None
        return f"user:{sub}:{role}"
    except UnauthorizedError:
        return None


def resolve_policy(
    method: str,
    path: str,
    *,
    has_auth: bool,
    settings: Settings,
) -> RateLimitPolicy | None:
    """Select the single most specific rate-limit policy (no double-counting)."""
    upper_method = method.upper()
    if upper_method == "OPTIONS" or path in _EXEMPT_PATHS:
        return None

    # Route-specific sensitive policies evaluated BEFORE general policies.
    if upper_method == "POST" and path == "/api/auth/login":
        return RateLimitPolicy("login", int(settings.rate_limit_login_per_min), 60, "ip")
    if upper_method == "POST" and path == "/api/auth/register":
        return RateLimitPolicy("register", int(settings.rate_limit_register_per_hour), 3600, "ip")
    if upper_method == "POST" and path == "/api/payments/initiate":
        return RateLimitPolicy(
            "payment_initiate", int(settings.rate_limit_payment_init_per_min), 60, "user_or_ip"
        )
    if upper_method == "POST" and path == "/api/payments/webhook":
        return RateLimitPolicy(
            "payment_webhook", int(settings.rate_limit_payment_webhook_per_min), 60, "ip"
        )
    if upper_method == "POST" and path == "/api/support/ask":
        return RateLimitPolicy(
            "support_ask", int(settings.rate_limit_support_per_min), 60, "user_or_ip"
        )
    if upper_method == "POST" and path == "/api/orders":
        return RateLimitPolicy(
            "order_create", int(settings.rate_limit_order_create_per_min), 60, "user_or_ip"
        )
    if upper_method == "POST" and _RIDER_LOCATION_PATH_RE.match(path):
        return RateLimitPolicy(
            "rider_location", int(settings.rate_limit_rider_location_per_min), 60, "user_or_ip"
        )

    if has_auth:
        return RateLimitPolicy(
            "general_auth", int(settings.rate_limit_general_auth_per_min), 60, "user_or_ip"
        )
    return RateLimitPolicy(
        "general_anon", int(settings.rate_limit_general_anon_per_min), 60, "ip"
    )


def build_rate_limit_key(
    *,
    policy: RateLimitPolicy,
    raw_identity: str,
    now_ts: float | None = None,
) -> tuple[str, int]:
    """Return `(redis_key, reset_epoch_seconds)` without leaking PII into key names."""
    ts = int(now_ts if now_ts is not None else time.time())
    bucket = ts // policy.window_seconds
    reset_at = (bucket + 1) * policy.window_seconds
    hashed = _hash_identity(raw_identity)
    return f"ratelimit:{policy.name}:{hashed}:{bucket}", reset_at


def _maybe_warn_redis_outage(exc: Exception, *, fail_open: bool, policy_name: str) -> None:
    global _last_redis_warn_monotonic
    now_mono = time.monotonic()
    if (now_mono - _last_redis_warn_monotonic) >= _REDIS_WARN_INTERVAL_SECONDS:
        _last_redis_warn_monotonic = now_mono
        logger.warning(
            "Rate limiter Redis unavailable",
            extra={
                "policy": policy_name,
                "fail_open": fail_open,
                "error_type": type(exc).__name__,
            },
        )


def check_rate_limit(
    redis: Redis | None,
    *,
    policy: RateLimitPolicy,
    raw_identity: str,
    settings: Settings,
    now_ts: float | None = None,
) -> RateLimitDecision:
    """Atomically increment and evaluate a request against the given policy."""
    ts = now_ts if now_ts is not None else time.time()
    key, reset_at = build_rate_limit_key(policy=policy, raw_identity=raw_identity, now_ts=ts)

    if redis is None:
        _maybe_warn_redis_outage(
            ConnectionError("Redis client is None"),
            fail_open=settings.rate_limit_redis_fail_open,
            policy_name=policy.name,
        )
        return RateLimitDecision(
            allowed=bool(settings.rate_limit_redis_fail_open),
            policy_name=policy.name,
            limit=policy.limit,
            remaining=policy.limit if settings.rate_limit_redis_fail_open else 0,
            reset_at=reset_at,
            retry_after=0 if settings.rate_limit_redis_fail_open else policy.window_seconds,
            redis_unavailable=True,
        )

    try:
        raw_res: Any = redis.eval(RATE_LIMIT_LUA_SCRIPT, 1, key, policy.window_seconds)
        current_count = int(raw_res[0])
        ttl = int(raw_res[1])
        retry_after = max(1, ttl if ttl > 0 else policy.window_seconds)
        allowed = current_count <= policy.limit
        remaining = max(0, policy.limit - current_count)
        return RateLimitDecision(
            allowed=allowed,
            policy_name=policy.name,
            limit=policy.limit,
            remaining=remaining,
            reset_at=reset_at,
            retry_after=0 if allowed else retry_after,
            redis_unavailable=False,
        )
    except (RedisError, AttributeError, ValueError, TypeError) as exc:
        _maybe_warn_redis_outage(
            exc,
            fail_open=settings.rate_limit_redis_fail_open,
            policy_name=policy.name,
        )
        return RateLimitDecision(
            allowed=bool(settings.rate_limit_redis_fail_open),
            policy_name=policy.name,
            limit=policy.limit,
            remaining=policy.limit if settings.rate_limit_redis_fail_open else 0,
            reset_at=reset_at,
            retry_after=0 if settings.rate_limit_redis_fail_open else max(1, math.ceil(policy.window_seconds / 6)),
            redis_unavailable=True,
        )
