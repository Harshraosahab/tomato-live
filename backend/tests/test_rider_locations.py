"""Comprehensive Part 6 tests: rider GPS location, Redis GEO, presence, stale detection, and live Memurai."""

import math
import uuid
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config.settings import Settings, get_settings
from app.core.security import create_access_token, hash_password
from app.database.redis import get_redis
from app.database.session import get_db
from app.main import create_app
from app.models import (
    AccountStatus,
    Base,
    RiderAvailability,
    RiderLocation,
    RiderProfile,
    User,
    UserRole,
    VehicleType,
)
from app.services.rider_location_service import (
    RIDER_GEO_KEY,
    RIDER_LAST_SEEN_KEY,
    _meta_key,
    detect_and_mark_stale_riders,
    find_nearby_riders,
    get_rider_latest_location,
    record_rider_location,
)
from app.schemas.rider import RiderLocationUpdateRequest


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


class InMemoryRedisGeoFake:
    """Minimal deterministic Redis GEO + Hash + Pipeline fake for isolated unit tests."""

    def __init__(self) -> None:
        self.geo: dict[str, dict[str, tuple[float, float]]] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.ttls: dict[str, int] = {}

    def pipeline(self, transaction: bool = True):
        return _FakePipeline(self)

    def geoadd(self, key: str, values: tuple[float, float, str]) -> int:
        lng, lat, member = values
        self.geo.setdefault(key, {})[str(member)] = (float(lng), float(lat))
        return 1

    def geopos(self, key: str, member: str):
        pos = self.geo.get(key, {}).get(str(member))
        return [pos] if pos else [None]

    def zrange(self, key: str, start: int, end: int) -> list[str]:
        members = list(self.geo.get(key, {}).keys())
        if end == -1:
            return members[start:]
        return members[start : end + 1]

    def geosearch(self, key: str, *, longitude: float, latitude: float, radius: float, unit: str = "km", withdist: bool = True, withcoord: bool = True, sort: str = "ASC", count: int = 10):
        rows = []
        for member, (lng, lat) in self.geo.get(key, {}).items():
            dist = _haversine_km(latitude, longitude, lat, lng)
            if dist <= radius:
                rows.append([member, dist, (lng, lat)])
        rows.sort(key=lambda r: r[1], reverse=(sort == "DESC"))
        return rows[:count]

    def hset(self, key: str, field: str | None = None, value: str | None = None, mapping: dict[str, str] | None = None) -> int:
        target = self.hashes.setdefault(key, {})
        if mapping:
            target.update({str(k): str(v) for k, v in mapping.items()})
        elif field is not None and value is not None:
            target[str(field)] = str(value)
        return 1

    def hget(self, key: str, field: str) -> str | None:
        return self.hashes.get(key, {}).get(str(field))

    def hmget(self, key: str, fields: list[str]) -> list[str | None]:
        h = self.hashes.get(key, {})
        return [h.get(str(f)) for f in fields]

    def hgetall(self, key: str) -> dict[str, str]:
        return dict(self.hashes.get(key, {}))

    def hdel(self, key: str, field: str) -> int:
        return 1 if self.hashes.get(key, {}).pop(str(field), None) is not None else 0

    def zrem(self, key: str, member: str) -> int:
        return 1 if self.geo.get(key, {}).pop(str(member), None) is not None else 0

    def delete(self, key: str) -> int:
        existed = key in self.hashes or key in self.geo
        self.hashes.pop(key, None)
        self.geo.pop(key, None)
        self.ttls.pop(key, None)
        return 1 if existed else 0

    def expire(self, key: str, seconds: int) -> bool:
        if key in self.hashes or key in self.geo:
            self.ttls[key] = int(seconds)
            return True
        return False

    def ttl(self, key: str) -> int:
        if key not in self.hashes and key not in self.geo:
            return -2
        return self.ttls.get(key, -1)


class _FakePipeline:
    def __init__(self, backend: InMemoryRedisGeoFake) -> None:
        self._backend = backend
        self._ops: list[tuple[str, tuple, dict]] = []

    def __getattr__(self, name: str):
        def _recorder(*args, **kwargs):
            self._ops.append((name, args, kwargs))
            return self
        return _recorder

    def execute(self):
        return [getattr(self._backend, name)(*args, **kwargs) for name, args, kwargs in self._ops]


@pytest.fixture
def rider_env() -> Generator[dict, None, None]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fks(dbapi_conn, _record) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    fake_redis = InMemoryRedisGeoFake()

    settings = Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="test",
        DEBUG=False,
        DATABASE_URL="sqlite:///:memory:",
        REDIS_URL="redis://localhost:6379/15",
        JWT_SECRET_KEY="part6-test-only-jwt-secret-key-with-sufficient-entropy",
        JWT_ALGORITHM="HS256",
        RIDER_STALE_AFTER_SECONDS=60,
    )

    app = create_app(settings=settings)

    def _override_db() -> Generator[Session, None, None]:
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis] = lambda: fake_redis

    with sf() as db:
        rider1_user = User(
            full_name="Rider One",
            email="r1@example.com",
            phone_number="+919000000101",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        rider2_user = User(
            full_name="Rider Two",
            email="r2@example.com",
            phone_number="+919000000102",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        customer = User(
            full_name="Customer",
            email="cust_loc@example.com",
            phone_number="+919000000103",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        admin = User(
            full_name="Admin",
            email="admin_loc@example.com",
            phone_number="+919000000104",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.ADMIN,
            account_status=AccountStatus.ACTIVE,
        )
        db.add_all([rider1_user, rider2_user, customer, admin])
        db.flush()

        p1 = RiderProfile(user_id=rider1_user.id, vehicle_type=VehicleType.SCOOTER, availability_status=RiderAvailability.AVAILABLE)
        p2 = RiderProfile(user_id=rider2_user.id, vehicle_type=VehicleType.BICYCLE, availability_status=RiderAvailability.OFFLINE)
        db.add_all([p1, p2])
        db.commit()

        tokens = {
            "rider1": create_access_token(rider1_user.id, rider1_user.role, settings)[0],
            "rider2": create_access_token(rider2_user.id, rider2_user.role, settings)[0],
            "customer": create_access_token(customer.id, customer.role, settings)[0],
            "admin": create_access_token(admin.id, admin.role, settings)[0],
        }
        ids = {
            "r1_profile": str(p1.id),
            "r1_user": str(rider1_user.id),
            "r2_profile": str(p2.id),
            "r2_user": str(rider2_user.id),
        }

    with TestClient(app, raise_server_exceptions=False) as client:
        yield {"app": app, "client": client, "tokens": tokens, "ids": ids, "sf": sf, "redis": fake_redis, "settings": settings}

    engine.dispose()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# API Validation & Authorization Tests
# ---------------------------------------------------------------------------

def test_valid_location_update_and_geo_retrieval(rider_env: dict) -> None:
    client, tokens, ids, redis, settings = (
        rider_env["client"],
        rider_env["tokens"],
        rider_env["ids"],
        rider_env["redis"],
        rider_env["settings"],
    )

    payload = {"lat": 30.9010, "lng": 75.8573, "accuracy": 10.5, "heading": 180, "speed": 5.2}
    resp = client.post(
        f"/api/riders/{ids['r1_profile']}/location",
        json=payload,
        headers=_auth(tokens["rider1"]),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["rider_id"] == ids["r1_profile"]
    assert body["lat"] == 30.9010
    assert body["lng"] == 75.8573
    assert body["location_fresh"] is True
    assert body["is_online"] is True
    assert body["availability_status"] == "available"
    assert "last_seen_at" in body

    latest = get_rider_latest_location(redis, ids["r1_profile"], settings=settings)
    assert latest is not None
    assert latest["lat"] == 30.9010
    assert latest["lng"] == 75.8573
    assert latest["accuracy"] == 10.5
    assert latest["location_fresh"] is True


def test_invalid_coordinates_and_optional_fields_rejected(rider_env: dict) -> None:
    client, tokens, ids = rider_env["client"], rider_env["tokens"], rider_env["ids"]
    url = f"/api/riders/{ids['r1_profile']}/location"

    for bad in (
        {"lat": 91.0, "lng": 75.0},
        {"lat": -91.0, "lng": 75.0},
        {"lat": 30.0, "lng": 181.0},
        {"lat": 30.0, "lng": -181.0},
        {"lat": 30.0, "lng": 75.0, "accuracy": -1.0},
        {"lat": 30.0, "lng": 75.0, "heading": 361.0},
        {"lat": 30.0, "lng": 75.0, "speed": -2.0},
    ):
        r = client.post(url, json=bad, headers=_auth(tokens["rider1"]))
        assert r.status_code == 422


def test_location_update_auth_and_ownership_checks(rider_env: dict) -> None:
    client, tokens, ids = rider_env["client"], rider_env["tokens"], rider_env["ids"]
    payload = {"lat": 30.9010, "lng": 75.8573}

    # Unauthenticated -> 401
    assert client.post(f"/api/riders/{ids['r1_profile']}/location", json=payload).status_code == 401
    # Customer -> 403
    assert client.post(f"/api/riders/{ids['r1_profile']}/location", json=payload, headers=_auth(tokens["customer"])).status_code == 403
    # Rider 1 updating Rider 2 -> 403
    assert client.post(f"/api/riders/{ids['r2_profile']}/location", json=payload, headers=_auth(tokens["rider1"])).status_code == 403
    # Rider 1 updating via own user_id -> allowed
    assert client.post(f"/api/riders/{ids['r1_user']}/location", json=payload, headers=_auth(tokens["rider1"])).status_code == 200
    # Admin updating Rider 2 -> allowed
    assert client.post(f"/api/riders/{ids['r2_profile']}/location", json=payload, headers=_auth(tokens["admin"])).status_code == 200


# ---------------------------------------------------------------------------
# Availability Separation, Stale Detection (Injectable Clock) & Nearby Lookup
# ---------------------------------------------------------------------------

def test_explicitly_offline_rider_stays_offline_on_gps_ping(rider_env: dict) -> None:
    """Presence becomes ONLINE from the fresh GPS ping, while explicit availability stays OFFLINE."""
    client, tokens, ids = rider_env["client"], rider_env["tokens"], rider_env["ids"]
    resp = client.post(
        f"/api/riders/{ids['r2_profile']}/location",
        json={"lat": 30.9010, "lng": 75.8573},
        headers=_auth(tokens["rider2"]),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["location_fresh"] is True
    assert body["presence_status"] == "online"
    assert body["is_online"] is True
    assert body["availability_status"] == "offline"

    me = client.get("/api/riders/me", headers=_auth(tokens["rider2"]))
    assert me.status_code == 200
    assert me.json()["presence_status"] == "online"
    assert me.json()["is_online"] is True
    assert me.json()["profile"]["availability_status"] == "offline"


def test_busy_rider_remains_busy_after_fresh_gps_ping(rider_env: dict) -> None:
    """Fresh GPS ping refreshes presence to ONLINE without changing BUSY availability."""
    client, tokens, ids, sf = rider_env["client"], rider_env["tokens"], rider_env["ids"], rider_env["sf"]
    with sf() as db:
        profile = db.get(RiderProfile, uuid.UUID(ids["r1_profile"]))
        profile.availability_status = RiderAvailability.BUSY
        db.commit()

    resp = client.post(
        f"/api/riders/{ids['r1_profile']}/location",
        json={"lat": 30.9020, "lng": 75.8580},
        headers=_auth(tokens["rider1"]),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["presence_status"] == "online"
    assert body["is_online"] is True
    assert body["availability_status"] == "busy"

    with sf() as db:
        db_profile = db.get(RiderProfile, uuid.UUID(ids["r1_profile"]))
        assert db_profile.availability_status == RiderAvailability.BUSY


def test_periodic_presence_sweeper_invokes_stale_detection(rider_env: dict) -> None:
    """Verify the periodic sweeper loop invokes detect_and_mark_stale_riders()."""
    import asyncio
    from app.workers.rider_presence_sweeper import presence_sweeper_loop, run_presence_sweep_once

    sf, redis, settings = rider_env["sf"], rider_env["redis"], rider_env["settings"]
    calls: list[dict] = []

    def _fake_detector(db, r, *, settings):
        calls.append({"db": db, "redis": r, "threshold": settings.rider_stale_after_seconds})
        return {"checked_at": "now", "stale_after_seconds": 60, "marked_offline": [], "removed_from_geo": []}

    stop_event = asyncio.Event()

    def _sweep_and_stop():
        res = run_presence_sweep_once(
            settings,
            session_factory=sf,
            redis_client=redis,
            detector=_fake_detector,
        )
        stop_event.set()
        return res

    asyncio.run(presence_sweeper_loop(settings, stop_event, sweep_fn=_sweep_and_stop))
    assert len(calls) == 1
    assert calls[0]["threshold"] == 60


def test_fastapi_lifespan_starts_and_stops_presence_sweeper_in_non_test_env() -> None:
    """Verify FastAPI lifespan actually launches and stops the sweeper when enabled."""
    from unittest.mock import patch

    invoked = False

    async def _fake_sweeper_loop(cfg, stop_event, *, sweep_fn=None):
        nonlocal invoked
        invoked = True
        assert cfg.rider_stale_after_seconds == 60
        await stop_event.wait()

    non_test_settings = Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="development",
        DEBUG=False,
        DATABASE_URL="sqlite:///:memory:",
        REDIS_URL="redis://localhost:6379/15",
        JWT_SECRET_KEY="part6-lifespan-test-jwt-secret-key-with-sufficient-entropy",
        RIDER_STALE_AFTER_SECONDS=60,
        RIDER_PRESENCE_SWEEPER_ENABLED=True,
        RIDER_PRESENCE_SWEEP_INTERVAL_SECONDS=15,
    )

    with (
        patch("app.main.init_db"),
        patch("app.main.dispose_db"),
        patch("app.main.init_redis"),
        patch("app.main.close_redis"),
        patch("app.main.presence_sweeper_loop", side_effect=_fake_sweeper_loop),
    ):
        app = create_app(settings=non_test_settings)
        with TestClient(app):
            assert invoked is True


def test_run_presence_sweep_once_executes_real_stale_detector(rider_env: dict) -> None:
    """Verify run_presence_sweep_once runs detect_and_mark_stale_riders against real state."""
    from app.workers.rider_presence_sweeper import run_presence_sweep_once

    sf, redis, ids, settings = rider_env["sf"], rider_env["redis"], rider_env["ids"], rider_env["settings"]
    old_ts = (datetime.now(timezone.utc) - timedelta(seconds=120)).timestamp()

    with sf() as db:
        p1 = db.get(RiderProfile, uuid.UUID(ids["r1_profile"]))
        p2 = db.get(RiderProfile, uuid.UUID(ids["r2_profile"]))
        p1.availability_status = RiderAvailability.AVAILABLE
        p2.availability_status = RiderAvailability.BUSY
        db.commit()

    redis.geoadd(RIDER_GEO_KEY, (75.8573, 30.9010, ids["r1_profile"]))
    redis.hset(RIDER_LAST_SEEN_KEY, ids["r1_profile"], str(old_ts))
    redis.geoadd(RIDER_GEO_KEY, (75.8580, 30.9020, ids["r2_profile"]))
    redis.hset(RIDER_LAST_SEEN_KEY, ids["r2_profile"], str(old_ts))

    result = run_presence_sweep_once(settings, session_factory=sf, redis_client=redis)
    assert result is not None
    assert ids["r1_profile"] in result["marked_offline"]
    assert ids["r2_profile"] not in result["marked_offline"]
    assert ids["r1_profile"] in result["removed_from_geo"]
    assert ids["r2_profile"] in result["removed_from_geo"]

    with sf() as db:
        assert db.get(RiderProfile, uuid.UUID(ids["r1_profile"])).availability_status == RiderAvailability.OFFLINE
        assert db.get(RiderProfile, uuid.UUID(ids["r2_profile"])).availability_status == RiderAvailability.BUSY


def test_stale_busy_rider_becomes_offline_presence_but_stays_busy(rider_env: dict) -> None:
    """After >60s without a ping, a BUSY rider has OFFLINE presence but remains BUSY."""
    sf, redis, ids, settings = rider_env["sf"], rider_env["redis"], rider_env["ids"], rider_env["settings"]
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)

    with sf() as db:
        profile = db.get(RiderProfile, uuid.UUID(ids["r1_profile"]))
        user = db.get(User, uuid.UUID(ids["r1_user"]))
        profile.availability_status = RiderAvailability.BUSY
        db.commit()

        record_rider_location(
            db, redis, rider_profile=profile, target_user=user,
            payload=RiderLocationUpdateRequest(lat=30.9010, lng=75.8573),
            settings=settings, now=t0,
        )

        # At t0 + 61s: presence is OFFLINE, removed from GEO/last_seen, but availability remains BUSY
        sweep = detect_and_mark_stale_riders(db, redis, settings=settings, now=t0 + timedelta(seconds=61))
        assert ids["r1_profile"] not in sweep["marked_offline"]
        assert ids["r1_profile"] in sweep["removed_from_geo"]

        db.refresh(profile)
        assert profile.availability_status == RiderAvailability.BUSY
        assert redis.geopos(RIDER_GEO_KEY, ids["r1_profile"]) == [None]

        latest = get_rider_latest_location(redis, ids["r1_profile"], settings=settings, now=t0 + timedelta(seconds=61))
        assert latest is not None
        assert latest["presence_status"] == "offline"
        assert latest["location_fresh"] is False
        assert latest["is_stale"] is True


def test_stale_detection_exact_60s_boundary_and_malformed_timestamp(rider_env: dict) -> None:
    """Exact 60s age stays online; 61s becomes offline; malformed Redis ts does not crash."""
    sf, redis, ids, settings = rider_env["sf"], rider_env["redis"], rider_env["ids"], rider_env["settings"]
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)

    with sf() as db:
        p1 = db.get(RiderProfile, uuid.UUID(ids["r1_profile"]))
        u1 = db.get(User, uuid.UUID(ids["r1_user"]))
        record_rider_location(
            db, redis, rider_profile=p1, target_user=u1,
            payload=RiderLocationUpdateRequest(lat=30.9010, lng=75.8573),
            settings=settings, now=t0,
        )

        # Inject a malformed timestamp for Rider 2 (who is marked AVAILABLE)
        p2 = db.get(RiderProfile, uuid.UUID(ids["r2_profile"]))
        p2.availability_status = RiderAvailability.AVAILABLE
        db.commit()
        redis.hset(RIDER_LAST_SEEN_KEY, ids["r2_profile"], "not-a-timestamp")
        redis.geoadd(RIDER_GEO_KEY, (75.85, 30.90, ids["r2_profile"]))

        # At exact t0 + 60s: Rider 1 is still fresh (not marked offline); Rider 2 is safely treated as stale
        res_60 = detect_and_mark_stale_riders(db, redis, settings=settings, now=t0 + timedelta(seconds=60))
        assert ids["r1_profile"] not in res_60["marked_offline"]
        assert ids["r2_profile"] in res_60["marked_offline"]
        assert ids["r2_profile"] in res_60["removed_from_geo"]

        # At t0 + 61s: Rider 1 now becomes stale/offline
        res_61 = detect_and_mark_stale_riders(db, redis, settings=settings, now=t0 + timedelta(seconds=61))
        assert ids["r1_profile"] in res_61["marked_offline"]
        assert ids["r1_profile"] in res_61["removed_from_geo"]


def test_stale_detection_cleans_orphan_geo_member(rider_env: dict) -> None:
    """Members in riders:geo missing from riders:last_seen are purged during sweep."""
    sf, redis, settings = rider_env["sf"], rider_env["redis"], rider_env["settings"]
    orphan_id = str(uuid.uuid4())
    redis.geoadd(RIDER_GEO_KEY, (75.8573, 30.9010, orphan_id))

    with sf() as db:
        res = detect_and_mark_stale_riders(db, redis, settings=settings)

    assert orphan_id in res["removed_from_geo"]
    assert redis.geopos(RIDER_GEO_KEY, orphan_id) == [None]


def test_postgresql_failure_via_http_returns_503_and_compensates_redis(rider_env: dict) -> None:
    """HTTP POST returns 503 and reverts Redis when DB commit fails after Redis write."""
    from unittest.mock import patch
    from sqlalchemy.exc import OperationalError

    app, tokens, ids, sf, redis, settings = (
        rider_env["app"], rider_env["tokens"], rider_env["ids"],
        rider_env["sf"], rider_env["redis"], rider_env["settings"],
    )

    # First valid ping through HTTP succeeds
    with TestClient(app, raise_server_exceptions=False) as client:
        ok = client.post(
            f"/api/riders/{ids['r1_profile']}/location",
            json={"lat": 30.9000, "lng": 75.8500},
            headers=_auth(tokens["rider1"]),
        )
        assert ok.status_code == 200
        first_recorded_at = ok.json()["recorded_at"]

        # Second ping fails during PostgreSQL commit
        def _failing_db():
            db = sf()
            try:
                with patch.object(db, "commit", side_effect=OperationalError("INSERT", {}, Exception("pg down"))):
                    yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = _failing_db
        failed = client.post(
            f"/api/riders/{ids['r1_profile']}/location",
            json={"lat": 31.1234, "lng": 76.1234},
            headers=_auth(tokens["rider1"]),
        )

    assert failed.status_code == 503
    assert failed.json()["success"] is False
    assert failed.json()["error"]["code"] == "SERVICE_UNAVAILABLE"

    latest = get_rider_latest_location(redis, ids["r1_profile"], settings=settings)
    assert latest is not None
    assert latest["lat"] == 30.9000
    assert latest["lng"] == 75.8500
    assert datetime.fromisoformat(latest["recorded_at"]) == datetime.fromisoformat(first_recorded_at)

    with sf() as db:
        assert db.scalar(select(func.count(RiderLocation.id))) == 1


def test_postgresql_failure_does_not_overwrite_newer_committed_ping(rider_env: dict) -> None:
    """Optimistic compensation guard prevents a slow failing ping from clobbering a newer ping."""
    from unittest.mock import patch
    from sqlalchemy.exc import OperationalError
    from app.core.exceptions import AppException
    from app.services.rider_location_service import _store_location_in_redis

    sf, redis, ids, settings = rider_env["sf"], rider_env["redis"], rider_env["ids"], rider_env["settings"]
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)
    t_stale_fail = t0 + timedelta(seconds=10)
    t_newer = t0 + timedelta(seconds=12)

    with sf() as db:
        profile = db.get(RiderProfile, uuid.UUID(ids["r1_profile"]))
        user = db.get(User, uuid.UUID(ids["r1_user"]))

        record_rider_location(
            db, redis, rider_profile=profile, target_user=user,
            payload=RiderLocationUpdateRequest(lat=30.9000, lng=75.8500),
            settings=settings, now=t0,
        )

        # Simulate a newer ping (t_newer) winning Redis right before t_stale_fail's DB commit fails.
        def _newer_wins_then_fail():
            _store_location_in_redis(
                redis,
                rider_id=ids["r1_profile"],
                lat=30.9999,
                lng=75.9999,
                accuracy=None,
                heading=None,
                speed=None,
                recorded_at=t_newer,
            )
            raise OperationalError("INSERT", {}, Exception("pg timeout"))

        with patch.object(db, "commit", side_effect=_newer_wins_then_fail):
            with pytest.raises(AppException) as exc_info:
                record_rider_location(
                    db, redis, rider_profile=profile, target_user=user,
                    payload=RiderLocationUpdateRequest(lat=30.9111, lng=75.9111),
                    settings=settings, now=t_stale_fail,
                )

        assert exc_info.value.status_code == 503
        latest = get_rider_latest_location(redis, ids["r1_profile"], settings=settings, now=t_newer + timedelta(seconds=1))
        assert latest is not None
        assert latest["lat"] == 30.9999
        assert latest["lng"] == 75.9999
        assert latest["recorded_at"] == t_newer.isoformat()


def test_postgresql_failure_with_redis_compensation_failure_still_returns_503(rider_env: dict) -> None:
    """If both DB commit and Redis compensation fail, endpoint still fails closed with 503."""
    from unittest.mock import patch
    from sqlalchemy.exc import OperationalError
    from app.core.exceptions import AppException

    sf, redis, ids, settings = rider_env["sf"], rider_env["redis"], rider_env["ids"], rider_env["settings"]

    with sf() as db:
        profile = db.get(RiderProfile, uuid.UUID(ids["r1_profile"]))
        user = db.get(User, uuid.UUID(ids["r1_user"]))

        real_pipeline = redis.pipeline
        call_count = 0

        def _fail_second_pipeline(transaction: bool = True):
            nonlocal call_count
            call_count += 1
            pipe = real_pipeline(transaction=transaction)
            if call_count == 2:
                pipe.execute = MagicMock(side_effect=RedisConnectionError("redis down during rollback"))
            return pipe

        with (
            patch.object(redis, "pipeline", side_effect=_fail_second_pipeline),
            patch.object(db, "commit", side_effect=OperationalError("INSERT", {}, Exception("pg down"))),
            pytest.raises(AppException) as exc_info,
        ):
            record_rider_location(
                db, redis, rider_profile=profile, target_user=user,
                payload=RiderLocationUpdateRequest(lat=30.9010, lng=75.8573),
                settings=settings,
            )

    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "SERVICE_UNAVAILABLE"


def test_postgresql_failure_restores_previous_meta_ttl(rider_env: dict) -> None:
    """Compensation preserves prior metadata hash TTL instead of extending it to 3600s."""
    from unittest.mock import patch
    from sqlalchemy.exc import OperationalError
    from app.core.exceptions import AppException

    sf, redis, ids, settings = rider_env["sf"], rider_env["redis"], rider_env["ids"], rider_env["settings"]
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)

    with sf() as db:
        profile = db.get(RiderProfile, uuid.UUID(ids["r1_profile"]))
        user = db.get(User, uuid.UUID(ids["r1_user"]))
        record_rider_location(
            db, redis, rider_profile=profile, target_user=user,
            payload=RiderLocationUpdateRequest(lat=30.9000, lng=75.8500),
            settings=settings, now=t0,
        )
        redis.expire(_meta_key(ids["r1_profile"]), 42)

        with patch.object(db, "commit", side_effect=OperationalError("INSERT", {}, Exception("pg down"))):
            with pytest.raises(AppException):
                record_rider_location(
                    db, redis, rider_profile=profile, target_user=user,
                    payload=RiderLocationUpdateRequest(lat=31.0000, lng=76.0000),
                    settings=settings, now=t0 + timedelta(seconds=5),
                )

    assert redis.ttl(_meta_key(ids["r1_profile"])) == 42


def test_postgresql_failure_after_redis_success_compensates_redis(rider_env: dict) -> None:
    """If DB commit fails after Redis write, Redis state is restored and API returns 503."""
    from unittest.mock import patch
    from sqlalchemy.exc import OperationalError

    sf, redis, ids, settings = rider_env["sf"], rider_env["redis"], rider_env["ids"], rider_env["settings"]
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)

    with sf() as db:
        profile = db.get(RiderProfile, uuid.UUID(ids["r1_profile"]))
        user = db.get(User, uuid.UUID(ids["r1_user"]))

        # Seed a known prior valid location
        record_rider_location(
            db, redis, rider_profile=profile, target_user=user,
            payload=RiderLocationUpdateRequest(lat=30.9000, lng=75.8500),
            settings=settings, now=t0,
        )

        # Simulate PostgreSQL commit failure on the second ping
        with patch.object(db, "commit", side_effect=OperationalError("INSERT", {}, Exception("pg down"))):
            from app.core.exceptions import AppException
            with pytest.raises(AppException) as exc_info:
                record_rider_location(
                    db, redis, rider_profile=profile, target_user=user,
                    payload=RiderLocationUpdateRequest(lat=31.0000, lng=76.0000),
                    settings=settings, now=t0 + timedelta(seconds=10),
                )
        assert exc_info.value.status_code == 503

        # Verify Redis was compensated back to the previous location (30.9000, 75.8500)
        latest = get_rider_latest_location(redis, ids["r1_profile"], settings=settings, now=t0 + timedelta(seconds=15))
        assert latest is not None
        assert latest["lat"] == 30.9000
        assert latest["lng"] == 75.8500
        assert latest["recorded_at"] == t0.isoformat()

        # Verify only the first row exists in PostgreSQL
        assert db.scalar(select(func.count(RiderLocation.id))) == 1


def test_postgresql_failure_with_no_prior_location_removes_redis_entry(rider_env: dict) -> None:
    """If DB fails on a rider's very first ping, newly written Redis keys are deleted."""
    from unittest.mock import patch
    from sqlalchemy.exc import OperationalError
    from app.core.exceptions import AppException

    sf, redis, ids, settings = rider_env["sf"], rider_env["redis"], rider_env["ids"], rider_env["settings"]
    with sf() as db:
        profile = db.get(RiderProfile, uuid.UUID(ids["r1_profile"]))
        user = db.get(User, uuid.UUID(ids["r1_user"]))

        with patch.object(db, "commit", side_effect=OperationalError("INSERT", {}, Exception("pg down"))):
            with pytest.raises(AppException) as exc_info:
                record_rider_location(
                    db, redis, rider_profile=profile, target_user=user,
                    payload=RiderLocationUpdateRequest(lat=30.9010, lng=75.8573),
                    settings=settings,
                )
        assert exc_info.value.status_code == 503
        assert get_rider_latest_location(redis, ids["r1_profile"], settings=settings) is None
        assert redis.geopos(RIDER_GEO_KEY, ids["r1_profile"]) == [None]


def test_rider_stale_after_60_seconds_with_injectable_clock(rider_env: dict) -> None:
    sf, redis, ids, settings = rider_env["sf"], rider_env["redis"], rider_env["ids"], rider_env["settings"]
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)

    with sf() as db:
        profile = db.get(RiderProfile, uuid.UUID(ids["r1_profile"]))
        user = db.get(User, uuid.UUID(ids["r1_user"]))
        record_rider_location(
            db,
            redis,
            rider_profile=profile,
            target_user=user,
            payload=RiderLocationUpdateRequest(lat=30.9010, lng=75.8573),
            settings=settings,
            now=t0,
        )

        # At t0 + 30s: still fresh, NOT marked offline
        res_30 = detect_and_mark_stale_riders(db, redis, settings=settings, now=t0 + timedelta(seconds=30))
        assert res_30["marked_offline"] == []

        # At t0 + 61s: stale -> removed from GEO & marked OFFLINE in DB
        res_61 = detect_and_mark_stale_riders(db, redis, settings=settings, now=t0 + timedelta(seconds=61))
        assert ids["r1_profile"] in res_61["marked_offline"]
        assert ids["r1_profile"] in res_61["removed_from_geo"]

        db.refresh(profile)
        assert profile.availability_status == RiderAvailability.OFFLINE
        assert redis.geopos(RIDER_GEO_KEY, ids["r1_profile"]) == [None]


def test_nearby_rider_lookup_sorts_and_filters_stale(rider_env: dict) -> None:
    sf, redis, ids, settings = rider_env["sf"], rider_env["redis"], rider_env["ids"], rider_env["settings"]
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)

    with sf() as db:
        p1 = db.get(RiderProfile, uuid.UUID(ids["r1_profile"]))
        u1 = db.get(User, uuid.UUID(ids["r1_user"]))
        p2 = db.get(RiderProfile, uuid.UUID(ids["r2_profile"]))
        u2 = db.get(User, uuid.UUID(ids["r2_user"]))

        # Rider 1 is close and fresh (t0 + 50s)
        record_rider_location(
            db, redis, rider_profile=p1, target_user=u1,
            payload=RiderLocationUpdateRequest(lat=30.9015, lng=75.8575),
            settings=settings, now=t0 + timedelta(seconds=50),
        )
        # Rider 2 is closer but stale (t0)
        record_rider_location(
            db, redis, rider_profile=p2, target_user=u2,
            payload=RiderLocationUpdateRequest(lat=30.9011, lng=75.8573),
            settings=settings, now=t0,
        )

    now = t0 + timedelta(seconds=70)
    fresh_only = find_nearby_riders(redis, lat=30.9010, lng=75.8573, radius_km=5.0, settings=settings, now=now)
    assert [r.rider_id for r in fresh_only] == [ids["r1_profile"]]

    with_stale = find_nearby_riders(redis, lat=30.9010, lng=75.8573, radius_km=5.0, include_stale=True, settings=settings, now=now)
    assert [r.rider_id for r in with_stale] == [ids["r2_profile"], ids["r1_profile"]]


def test_redis_unavailable_returns_503_and_does_not_write_db(rider_env: dict) -> None:
    app, tokens, ids, sf = rider_env["app"], rider_env["tokens"], rider_env["ids"], rider_env["sf"]

    broken_redis = MagicMock()
    broken_redis.geopos.side_effect = RedisConnectionError("redis down")
    broken_pipe = MagicMock()
    broken_pipe.execute.side_effect = RedisConnectionError("redis down")
    broken_redis.pipeline.return_value = broken_pipe

    app.dependency_overrides[get_redis] = lambda: broken_redis
    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.post(
            f"/api/riders/{ids['r1_profile']}/location",
            json={"lat": 30.9010, "lng": 75.8573},
            headers=_auth(tokens["rider1"]),
        )
    assert resp.status_code == 503
    assert resp.json()["success"] is False
    assert resp.json()["error"]["code"] == "SERVICE_UNAVAILABLE"

    with sf() as db:
        count = db.scalar(select(func.count(RiderLocation.id)))
        assert count == 0


def test_openapi_documents_rider_location_endpoints(rider_env: dict) -> None:
    schema = rider_env["client"].get("/openapi.json").json()
    assert "/api/riders/{rider_id}/location" in schema["paths"]
    assert "/api/riders/me" in schema["paths"]
    assert "/api/riders/me/availability" in schema["paths"]


# ---------------------------------------------------------------------------
# REAL Local Redis / Memurai Integration Test
# ---------------------------------------------------------------------------

@pytest.mark.integration
def test_live_redis_geo_round_trip_and_cleanup() -> None:
    """REAL Redis/Memurai test verifying GEOADD, GEOSEARCH, last-seen, and stale cleanup."""
    settings = get_settings()
    try:
        client = Redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=1.5, socket_timeout=1.5)
        client.ping()
    except Exception as exc:
        pytest.skip(f"Live Redis/Memurai unavailable: {type(exc).__name__}")

    test_rider_id = f"test-rider-{uuid.uuid4().hex[:10]}"
    try:
        t0 = datetime.now(timezone.utc)
        pipe = client.pipeline(transaction=True)
        pipe.geoadd(RIDER_GEO_KEY, (75.8573, 30.9010, test_rider_id))
        pipe.hset(RIDER_LAST_SEEN_KEY, test_rider_id, str(t0.timestamp()))
        pipe.hset(_meta_key(test_rider_id), mapping={"rider_id": test_rider_id, "lat": "30.901", "lng": "75.8573", "recorded_at": t0.isoformat(), "last_seen_ts": str(t0.timestamp())})
        pipe.execute()

        latest = get_rider_latest_location(client, test_rider_id, settings=settings, now=t0 + timedelta(seconds=5))
        assert latest is not None
        assert latest["location_fresh"] is True

        nearby = find_nearby_riders(client, lat=30.9010, lng=75.8573, radius_km=2.0, count=20, settings=settings, now=t0 + timedelta(seconds=5))
        assert any(r.rider_id == test_rider_id for r in nearby)

        # Past 60s threshold -> filtered out of fresh nearby lookup
        nearby_stale = find_nearby_riders(client, lat=30.9010, lng=75.8573, radius_km=2.0, count=20, settings=settings, now=t0 + timedelta(seconds=90))
        assert all(r.rider_id != test_rider_id for r in nearby_stale)
    finally:
        client.zrem(RIDER_GEO_KEY, test_rider_id)
        client.hdel(RIDER_LAST_SEEN_KEY, test_rider_id)
        client.delete(_meta_key(test_rider_id))
        client.close()
