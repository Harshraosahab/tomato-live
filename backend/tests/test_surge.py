"""Comprehensive Part 12 tests: surge zones, demand/supply, aging priority, caching, batching compat, auth, and live Redis/PG."""

import json
import math
import uuid
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.config.settings import Settings, get_settings
from app.core.security import create_access_token, hash_password
from app.database.redis import get_redis
from app.database.session import get_db
from app.main import create_app
from app.models import (
    AccountStatus,
    Base,
    Order,
    OrderStatus,
    Payment,
    PaymentStatus,
    Restaurant,
    RestaurantOperatingStatus,
    RiderAvailability,
    RiderProfile,
    User,
    UserRole,
    VehicleType,
)
from app.schemas.surge import SurgeLevel
from app.services.batch_service import try_create_and_assign_batch
from app.services.rider_location_service import RIDER_GEO_KEY, RIDER_LAST_SEEN_KEY, _meta_key
from app.services.surge_service import (
    SURGE_CACHE_KEY,
    classify_surge_level,
    compute_dispatch_priority_score,
    compute_surge_zones,
    prioritize_dispatch_jobs,
    zone_key_for_coords,
)


def _haversine(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


class InMemorySurgeRedis:
    def __init__(self) -> None:
        self.geo: dict[str, dict[str, tuple[float, float]]] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.kv: dict[str, str] = {}
        self.fail_kv = False

    def seed_rider(self, rider_id: uuid.UUID, lat: float, lng: float, ts: float) -> None:
        rid = str(rider_id)
        self.geo.setdefault(RIDER_GEO_KEY, {})[rid] = (lng, lat)
        self.hashes.setdefault(RIDER_LAST_SEEN_KEY, {})[rid] = str(ts)
        self.hashes[_meta_key(rid)] = {
            "rider_id": rid,
            "lat": str(lat),
            "lng": str(lng),
            "recorded_at": datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
            "last_seen_ts": str(ts),
        }

    def geosearch(self, key: str, *, longitude: float, latitude: float, radius: float, unit: str = "km", withdist: bool = True, withcoord: bool = True, sort: str = "ASC", count: int = 100):
        del unit, withdist, withcoord
        rows = []
        for member, (lng, lat) in self.geo.get(key, {}).items():
            d = _haversine(latitude, longitude, lat, lng)
            if d <= radius:
                rows.append([member, d, (lng, lat)])
        rows.sort(key=lambda r: r[1], reverse=(sort == "DESC"))
        return rows[:count]

    def geopos(self, key: str, member: str):
        pos = self.geo.get(key, {}).get(str(member))
        return [pos] if pos else [None]

    def hget(self, key: str, field: str) -> str | None:
        return self.hashes.get(key, {}).get(str(field))

    def hmget(self, key: str, fields: list[str]) -> list[str | None]:
        h = self.hashes.get(key, {})
        return [h.get(str(f)) for f in fields]

    def hgetall(self, key: str) -> dict[str, str]:
        return dict(self.hashes.get(key, {}))

    def get(self, key: str) -> str | None:
        if self.fail_kv:
            raise RedisConnectionError("Redis cache down")
        return self.kv.get(str(key))

    def set(self, key: str, value: str, ex: int | None = None, nx: bool = False) -> bool:
        del ex
        if self.fail_kv:
            raise RedisConnectionError("Redis cache down")
        if nx and str(key) in self.kv:
            return False
        self.kv[str(key)] = str(value)
        return True

    def delete(self, key: str) -> int:
        return 1 if self.kv.pop(str(key), None) is not None else 0

    def xadd(self, *args, **kwargs) -> str:
        return "1-0"

    def expire(self, *args, **kwargs) -> bool:
        return True

    def publish(self, *args, **kwargs) -> int:
        return 0

    def xrevrange(self, *args, **kwargs) -> list:
        return []


@pytest.fixture
def surge_env(tmp_path: Path) -> Generator[dict, None, None]:
    db_file = tmp_path / "surge_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _fk_on(conn, _rec) -> None:
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    redis = InMemorySurgeRedis()
    now = datetime.now(timezone.utc)

    settings = Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="test",
        DEBUG=False,
        DATABASE_URL=f"sqlite:///{db_file.as_posix()}",
        REDIS_URL="redis://localhost:6379/15",
        JWT_SECRET_KEY="part12-test-only-jwt-secret-key-with-sufficient-entropy",
        JWT_ALGORITHM="HS256",
        ACCESS_TOKEN_EXPIRE_MINUTES=30,
        CORS_ORIGINS="http://localhost:5173",
        SURGE_DISPATCH_ENABLED=True,
        SURGE_ZONE_RADIUS_KM=3.0,
        SURGE_LOOKBACK_MINUTES=15,
        SURGE_MIN_ORDERS=3,
        SURGE_MEDIUM_THRESHOLD=1.3,
        SURGE_HIGH_THRESHOLD=2.0,
        SURGE_MAX_PRIORITY_MULTIPLIER=2.0,
        SURGE_REFRESH_INTERVAL_SECONDS=30,
        SURGE_MAX_WAIT_SECONDS=180,
        BATCHING_ENABLED=True,
        BATCH_MAX_ORDERS=2,
        BATCH_MAX_PICKUP_DISTANCE_KM=2.0,
        BATCH_MAX_DELIVERY_DISTANCE_KM=3.0,
        BATCH_MAX_ROUTE_DISTANCE_KM=12.0,
    )

    app = create_app(settings=settings)

    def _override_db() -> Generator[Session, None, None]:
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis] = lambda: redis

    with sf() as db:
        cust = User(full_name="Cust Secret", email="sc@example.com", phone_number="+917700000001", password_hash=hash_password("Pass1234!"), role=UserRole.CUSTOMER, account_status=AccountStatus.ACTIVE)
        own = User(full_name="Own", email="so@example.com", phone_number="+917700000002", password_hash=hash_password("Pass1234!"), role=UserRole.RESTAURANT, account_status=AccountStatus.ACTIVE)
        rid_avail = User(full_name="Rider Avail", email="sra@example.com", phone_number="+917700000003", password_hash=hash_password("Pass1234!"), role=UserRole.RIDER, account_status=AccountStatus.ACTIVE)
        rid_busy = User(full_name="Rider Busy", email="srb@example.com", phone_number="+917700000004", password_hash=hash_password("Pass1234!"), role=UserRole.RIDER, account_status=AccountStatus.ACTIVE)
        rid_inact = User(full_name="Rider Inactive", email="sri@example.com", phone_number="+917700000005", password_hash=hash_password("Pass1234!"), role=UserRole.RIDER, account_status=AccountStatus.INACTIVE)
        adm = User(full_name="Admin", email="sa@example.com", phone_number="+917700000006", password_hash=hash_password("Pass1234!"), role=UserRole.ADMIN, account_status=AccountStatus.ACTIVE)
        db.add_all([cust, own, rid_avail, rid_busy, rid_inact, adm])
        db.flush()

        rp_avail = RiderProfile(user_id=rid_avail.id, vehicle_type=VehicleType.MOTORCYCLE, availability_status=RiderAvailability.AVAILABLE, max_order_capacity=2, current_active_order_count=1)
        rp_busy = RiderProfile(user_id=rid_busy.id, vehicle_type=VehicleType.SCOOTER, availability_status=RiderAvailability.BUSY, max_order_capacity=1, current_active_order_count=1)
        rp_inact = RiderProfile(user_id=rid_inact.id, vehicle_type=VehicleType.SCOOTER, availability_status=RiderAvailability.AVAILABLE, max_order_capacity=2, current_active_order_count=0)
        rest_a = Restaurant(owner_user_id=own.id, name="Zone A Kitchen", address="Addr A", latitude=Decimal("12.971600"), longitude=Decimal("77.594600"), operating_status=RestaurantOperatingStatus.OPEN)
        rest_b = Restaurant(owner_user_id=own.id, name="Zone B Kitchen", address="Addr B", latitude=Decimal("13.100000"), longitude=Decimal("77.700000"), operating_status=RestaurantOperatingStatus.OPEN)
        db.add_all([rp_avail, rp_busy, rp_inact, rest_a, rest_b])
        db.flush()

        # Zone A: 3 eligible paid READY_FOR_PICKUP orders + 1 unpaid + 1 cancelled + 1 delivered + 1 assigned
        eligible_a: list[Order] = []
        for idx in range(3):
            o = Order(customer_user_id=cust.id, restaurant_id=rest_a.id, order_status=OrderStatus.READY_FOR_PICKUP, delivery_address=f"Priv A {idx}", delivery_latitude=Decimal("12.975000"), delivery_longitude=Decimal("77.598000"), subtotal=Decimal("100.00"), delivery_fee=Decimal("40.00"), total=Decimal("140.00"), idempotency_key=f"sa-{idx}-{uuid.uuid4().hex}", created_at=now - timedelta(minutes=2), updated_at=now - timedelta(minutes=2))
            db.add(o)
            db.flush()
            db.add(Payment(order_id=o.id, payment_provider="sandbox_local", provider_transaction_id=f"tx-sa-{idx}", amount=Decimal("140.00"), payment_status=PaymentStatus.SUCCESSFUL))
            eligible_a.append(o)

        # Excluded orders in Zone A
        db.add_all([
            Order(customer_user_id=cust.id, restaurant_id=rest_a.id, order_status=OrderStatus.READY_FOR_PICKUP, delivery_address="Unpaid", delivery_latitude=Decimal("12.975"), delivery_longitude=Decimal("77.598"), subtotal=Decimal("100"), delivery_fee=Decimal("40"), total=Decimal("140"), idempotency_key=f"unp-{uuid.uuid4().hex}", updated_at=now),
            Order(customer_user_id=cust.id, restaurant_id=rest_a.id, order_status=OrderStatus.CANCELLED, delivery_address="Canc", delivery_latitude=Decimal("12.975"), delivery_longitude=Decimal("77.598"), subtotal=Decimal("100"), delivery_fee=Decimal("40"), total=Decimal("140"), idempotency_key=f"can-{uuid.uuid4().hex}", updated_at=now),
            Order(customer_user_id=cust.id, restaurant_id=rest_a.id, order_status=OrderStatus.DELIVERED, delivery_address="Del", delivery_latitude=Decimal("12.975"), delivery_longitude=Decimal("77.598"), subtotal=Decimal("100"), delivery_fee=Decimal("40"), total=Decimal("140"), idempotency_key=f"del-{uuid.uuid4().hex}", updated_at=now),
            Order(customer_user_id=cust.id, restaurant_id=rest_a.id, assigned_rider_id=rp_busy.id, order_status=OrderStatus.ASSIGNED, delivery_address="Asgn", delivery_latitude=Decimal("12.975"), delivery_longitude=Decimal("77.598"), subtotal=Decimal("100"), delivery_fee=Decimal("40"), total=Decimal("140"), idempotency_key=f"asg-{uuid.uuid4().hex}", updated_at=now),
        ])
        db.commit()

        # Seed riders: 1 available (cap 2, active 1 -> counts!), 1 busy/full, 1 inactive, 1 stale
        redis.seed_rider(rp_avail.id, 12.9716, 77.5946, now.timestamp())
        redis.seed_rider(rp_busy.id, 12.9718, 77.5948, now.timestamp())
        redis.seed_rider(rp_inact.id, 12.9717, 77.5947, now.timestamp())
        # Old timestamp (>60s)
        stale_rp_id = uuid.uuid4()
        redis.seed_rider(stale_rp_id, 12.9715, 77.5945, (now - timedelta(seconds=120)).timestamp())

        def _hdr(u: User) -> dict[str, str]:
            tok, _ = create_access_token(u.id, u.role, settings)
            return {"Authorization": f"Bearer {tok}"}

        yield {
            "client": TestClient(app),
            "sf": sf,
            "redis": redis,
            "settings": settings,
            "now": now,
            "headers": {"cust": _hdr(cust), "own": _hdr(own), "rid": _hdr(rid_avail), "adm": _hdr(adm)},
            "rp_avail": rp_avail,
            "rest_a": rest_a,
            "rest_b": rest_b,
            "cust": cust,
            "eligible_a": eligible_a,
        }
    engine.dispose()


def test_surge_classification_levels_zero_supply_and_aging(surge_env: dict) -> None:
    """Tests 1–6, 15–17: All surge levels, zero supply safety, capped multiplier, waiting-time aging."""
    s: Settings = surge_env["settings"]

    # INSUFFICIENT_DATA
    lvl, mult, _, _, _ = classify_surge_level(demand_count=2, available_supply_count=1, settings=s)
    assert lvl == SurgeLevel.INSUFFICIENT_DATA and mult == 1.0

    # NORMAL
    lvl, mult, ratio, zs, _ = classify_surge_level(demand_count=3, available_supply_count=3, settings=s)
    assert lvl == SurgeLevel.NORMAL and mult == 1.0 and ratio == 1.0 and zs is False

    # MEDIUM
    lvl, mult, ratio, _, _ = classify_surge_level(demand_count=4, available_supply_count=3, settings=s)
    assert lvl == SurgeLevel.MEDIUM and 1.0 < mult <= s.surge_max_priority_multiplier and ratio == 1.33

    # HIGH
    lvl, mult, ratio, _, _ = classify_surge_level(demand_count=6, available_supply_count=3, settings=s)
    assert lvl == SurgeLevel.HIGH and 1.0 < mult <= s.surge_max_priority_multiplier and ratio == 2.0

    # CRITICAL
    lvl, mult, ratio, _, _ = classify_surge_level(demand_count=10, available_supply_count=2, settings=s)
    assert lvl == SurgeLevel.CRITICAL and mult == s.surge_max_priority_multiplier and ratio == 5.0

    # Zero supply safe (no division by zero, no inf/NaN)
    lvl, mult, ratio, zs, _ = classify_surge_level(demand_count=4, available_supply_count=0, settings=s)
    assert lvl == SurgeLevel.CRITICAL and ratio is None and zs is True and math.isfinite(mult)

    # Multiplier never exceeds configured cap
    assert compute_dispatch_priority_score(priority_multiplier=999.0, wait_seconds=0.0, settings=s) == 2.0

    # Waiting-time aging prevents starvation of lower-demand order
    fresh_critical = compute_dispatch_priority_score(priority_multiplier=2.0, wait_seconds=5.0, settings=s)
    aged_normal = compute_dispatch_priority_score(priority_multiplier=1.0, wait_seconds=360.0, settings=s)
    assert aged_normal > fresh_critical


def test_demand_supply_exclusions_caching_and_redis_fallback(surge_env: dict) -> None:
    """Tests 7–14, 18–21: Excludes unpaid/cancelled/delivered/assigned/stale/inactive/full; caches & falls back on Redis error."""
    sf, redis, settings, now = surge_env["sf"], surge_env["redis"], surge_env["settings"], surge_env["now"]

    with sf() as db:
        zones, from_cache = compute_surge_zones(db, redis, settings=settings, now=now, use_cache=True)
    assert from_cache is False
    assert len(zones) == 1
    z = zones[0]
    assert z.demand_count == 3  # excludes unpaid, cancelled, delivered, assigned
    assert z.available_supply_count == 1  # rp_avail only (remaining capacity=1); excludes busy, inactive, stale
    assert z.busy_supply_count == 1
    assert z.surge_level == SurgeLevel.CRITICAL  # 3/1 = 3.0 >= crit_t (3.0)

    # Second call hits Redis cache
    assert SURGE_CACHE_KEY in redis.kv
    with sf() as db:
        _, from_cache_2 = compute_surge_zones(db, redis, settings=settings, now=now, use_cache=True)
    assert from_cache_2 is True

    # Redis outage safely falls back to live PG calculation without crashing
    redis.fail_kv = True
    with sf() as db:
        zones_fb, fc_fb = compute_surge_zones(db, redis, settings=settings, now=now, use_cache=True)
    assert fc_fb is False
    assert len(zones_fb) == 1
    assert zones_fb[0].demand_count == 3
    redis.fail_kv = False


def test_surge_priority_ordering_and_disabled_noop_and_batching_compat(surge_env: dict) -> None:
    """Tests 22–25: Surge prioritizes high-demand zone; disabled preserves order; batching still works cleanly."""
    sf, redis, settings, now = surge_env["sf"], surge_env["redis"], surge_env["settings"], surge_env["now"]

    # Add 1 low-demand order in Zone B
    with sf() as db:
        o_b = Order(customer_user_id=surge_env["cust"].id, restaurant_id=surge_env["rest_b"].id, order_status=OrderStatus.READY_FOR_PICKUP, delivery_address="Low", delivery_latitude=Decimal("13.102"), delivery_longitude=Decimal("77.702"), subtotal=Decimal("100"), delivery_fee=Decimal("40"), total=Decimal("140"), idempotency_key=f"sb-{uuid.uuid4().hex}", created_at=now - timedelta(minutes=2), updated_at=now - timedelta(minutes=2))
        db.add(o_b)
        db.commit()
        ob_id = o_b.id

    jobs = [
        ("1-0", {"order_id": str(ob_id)}),
        ("2-0", {"order_id": str(surge_env["eligible_a"][0].id)}),
    ]

    # Disabled -> preserves FIFO order unchanged
    disabled_cfg = settings.model_copy(update={"surge_dispatch_enabled": False})
    assert prioritize_dispatch_jobs(jobs, session_factory=sf, redis=redis, settings=disabled_cfg, now=now) == jobs

    # Enabled -> Zone A (CRITICAL) moves ahead of Zone B (INSUFFICIENT_DATA)
    redis.delete(SURGE_CACHE_KEY)
    ordered = prioritize_dispatch_jobs(jobs, session_factory=sf, redis=redis, settings=settings, now=now)
    assert ordered[0][1]["order_id"] == str(surge_env["eligible_a"][0].id)

    # Batching works when surge is enabled (free up rp_avail capacity to 2)
    with sf() as db:
        rp = db.get(RiderProfile, surge_env["rp_avail"].id)
        rp.current_active_order_count = 0
        rp.max_order_capacity = 2
        db.commit()
    with sf() as db:
        batch_res = try_create_and_assign_batch(db, redis, trigger_order_id=surge_env["eligible_a"][0].id, settings=settings, now=now)
    assert batch_res is not None and batch_res["outcome"] == "batch_created"

    # Verify customer order totals were NEVER altered by surge
    with sf() as db:
        for o in surge_env["eligible_a"]:
            reloaded = db.get(Order, o.id)
            assert reloaded is not None and reloaded.total == Decimal("140.00")


def test_surge_api_authorization_and_privacy(surge_env: dict) -> None:
    """Tests 29–31: Admin-only metrics, rider scoped priority, customer & restaurant denied, no PII leaked."""
    c: TestClient = surge_env["client"]
    h = surge_env["headers"]

    # Unauth -> 401
    assert c.get("/api/admin/dispatch/surge-metrics").status_code == 401
    assert c.get("/api/riders/me/dispatch-priority").status_code == 401

    # Customer & restaurant denied (403)
    assert c.get("/api/admin/dispatch/surge-metrics", headers=h["cust"]).status_code == 403
    assert c.get("/api/admin/dispatch/surge-zones", headers=h["own"]).status_code == 403
    assert c.get("/api/admin/dispatch/surge-zones", headers=h["rid"]).status_code == 403

    # Admin allowed; zero customer PII or exact delivery addresses leaked
    r_adm = c.get("/api/admin/dispatch/surge-metrics?refresh=true", headers=h["adm"])
    assert r_adm.status_code == 200
    body = r_adm.json()
    assert body["total_eligible_demand"] == 3
    raw = json.dumps(body)
    for forbidden in ("sc@example.com", "Cust Secret", "+917700000001", "Priv A 0"):
        assert forbidden not in raw

    zid = body["zones"][0]["zone_id"]
    assert c.get(f"/api/admin/dispatch/surge-zones/{zid}", headers=h["adm"]).status_code == 200
    assert c.get("/api/admin/dispatch/surge-zones/nonexistent_zone", headers=h["adm"]).status_code == 404

    # Rider priority endpoint returns own zone summary safely
    r_rid = c.get("/api/riders/me/dispatch-priority", headers=h["rid"])
    assert r_rid.status_code == 200
    assert r_rid.json()["rider_location_available"] is True
    assert r_rid.json()["zone_id"] == zid
    assert "Priv A" not in json.dumps(r_rid.json())


@pytest.mark.integration
def test_live_memurai_surge_cache_roundtrip_and_cleanup() -> None:
    """Verify real Memurai cache SET/GET/TTL/cleanup without flushing DB."""
    base = get_settings()
    try:
        redis = Redis.from_url(base.redis_url, decode_responses=True, socket_connect_timeout=1.5, socket_timeout=2.0)
        redis.ping()
    except Exception as exc:
        pytest.skip(f"Live Memurai/Redis unavailable: {type(exc).__name__}")

    key = f"test:part12:surge:{uuid.uuid4().hex[:8]}"
    try:
        sample = json.dumps([{"zone_id": "zone_1_1", "surge_level": "HIGH"}])
        redis.set(key, sample, ex=30)
        assert json.loads(redis.get(key))[0]["surge_level"] == "HIGH"
        ttl = redis.ttl(key)
        assert 1 <= ttl <= 30
    finally:
        redis.delete(key)
        redis.close()
