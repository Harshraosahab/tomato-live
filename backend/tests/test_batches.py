"""Comprehensive Part 11 tests: smart order batching, eligibility, route ordering, lifecycle, auth, tracking, and live PG concurrency."""

import json
import math
import threading
import uuid
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import create_engine, delete, event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.config.settings import Settings, get_settings
from app.core.security import create_access_token, hash_password
from app.database.redis import get_redis
from app.database.session import get_db
from app.main import create_app
from app.models import (
    AccountStatus,
    Base,
    BatchStatus,
    DispatchBatch,
    DispatchBatchOrder,
    DispatchOffer,
    DispatchOutboxEvent,
    Order,
    OrderStatus,
    OrderStatusHistory,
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
from app.services.batch_service import (
    are_orders_geo_compatible,
    build_greedy_batch_route,
    check_order_batch_eligibility,
    try_create_and_assign_batch,
)
from app.services.dispatch_service import process_dispatch_job
from app.services.order_service import transition_order_status
from app.services.rider_location_service import RIDER_GEO_KEY, RIDER_LAST_SEEN_KEY, _meta_key


def _haversine(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


class InMemoryBatchRedis:
    def __init__(self) -> None:
        self.geo: dict[str, dict[str, tuple[float, float]]] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.kv: dict[str, str] = {}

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

    def geosearch(self, key: str, *, longitude: float, latitude: float, radius: float, unit: str = "km", withdist: bool = True, withcoord: bool = True, sort: str = "ASC", count: int = 10):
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
        return self.kv.get(str(key))

    def set(self, key: str, value: str, ex: int | None = None, nx: bool = False) -> bool:
        del ex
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
def batch_env(tmp_path: Path) -> Generator[dict, None, None]:
    db_file = tmp_path / "batch_test.db"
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
    redis = InMemoryBatchRedis()
    now = datetime(2026, 12, 26, 10, 0, 0, tzinfo=timezone.utc)

    settings = Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="test",
        DEBUG=False,
        DATABASE_URL=f"sqlite:///{db_file.as_posix()}",
        REDIS_URL="redis://localhost:6379/15",
        JWT_SECRET_KEY="part11-test-only-jwt-secret-key-with-sufficient-entropy",
        JWT_ALGORITHM="HS256",
        ACCESS_TOKEN_EXPIRE_MINUTES=30,
        CORS_ORIGINS="http://localhost:5173",
        BATCHING_ENABLED=True,
        BATCH_MAX_ORDERS=2,
        BATCH_MAX_PICKUP_DISTANCE_KM=2.0,
        BATCH_MAX_DELIVERY_DISTANCE_KM=3.0,
        BATCH_MAX_ROUTE_DISTANCE_KM=12.0,
        ETA_AVERAGE_SPEED_KMH=25.0,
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
        c1 = User(full_name="Cust One Secret", email="c1@example.com", phone_number="+918800000001", password_hash=hash_password("Pass1234!"), role=UserRole.CUSTOMER, account_status=AccountStatus.ACTIVE)
        c2 = User(full_name="Cust Two Secret", email="c2@example.com", phone_number="+918800000002", password_hash=hash_password("Pass1234!"), role=UserRole.CUSTOMER, account_status=AccountStatus.ACTIVE)
        own1 = User(full_name="Owner One", email="o1@example.com", phone_number="+918800000003", password_hash=hash_password("Pass1234!"), role=UserRole.RESTAURANT, account_status=AccountStatus.ACTIVE)
        own2 = User(full_name="Owner Two", email="o2@example.com", phone_number="+918800000004", password_hash=hash_password("Pass1234!"), role=UserRole.RESTAURANT, account_status=AccountStatus.ACTIVE)
        rid_u = User(full_name="Rider Batch", email="rb@example.com", phone_number="+918800000005", password_hash=hash_password("Pass1234!"), role=UserRole.RIDER, account_status=AccountStatus.ACTIVE)
        other_rid_u = User(full_name="Other Rider", email="or@example.com", phone_number="+918800000006", password_hash=hash_password("Pass1234!"), role=UserRole.RIDER, account_status=AccountStatus.ACTIVE)
        adm = User(full_name="Admin", email="adm@example.com", phone_number="+918800000007", password_hash=hash_password("Pass1234!"), role=UserRole.ADMIN, account_status=AccountStatus.ACTIVE)
        db.add_all([c1, c2, own1, own2, rid_u, other_rid_u, adm])
        db.flush()

        rp = RiderProfile(user_id=rid_u.id, vehicle_type=VehicleType.MOTORCYCLE, availability_status=RiderAvailability.AVAILABLE, max_order_capacity=2, current_active_order_count=0)
        other_rp = RiderProfile(user_id=other_rid_u.id, vehicle_type=VehicleType.SCOOTER, availability_status=RiderAvailability.AVAILABLE, max_order_capacity=1, current_active_order_count=0)
        rest1 = Restaurant(owner_user_id=own1.id, name="Rest A", address="MG Road A", latitude=Decimal("12.971600"), longitude=Decimal("77.594600"), operating_status=RestaurantOperatingStatus.OPEN)
        rest2 = Restaurant(owner_user_id=own2.id, name="Rest B", address="MG Road B", latitude=Decimal("12.973000"), longitude=Decimal("77.596000"), operating_status=RestaurantOperatingStatus.OPEN)
        db.add_all([rp, other_rp, rest1, rest2])
        db.flush()

        o1 = Order(customer_user_id=c1.id, restaurant_id=rest1.id, order_status=OrderStatus.READY_FOR_PICKUP, delivery_address="Private Addr 1", delivery_latitude=Decimal("12.978000"), delivery_longitude=Decimal("77.605000"), subtotal=Decimal("200.00"), delivery_fee=Decimal("40.00"), total=Decimal("240.00"), idempotency_key=f"b1-{uuid.uuid4().hex}", created_at=now - timedelta(minutes=5))
        o2 = Order(customer_user_id=c2.id, restaurant_id=rest2.id, order_status=OrderStatus.READY_FOR_PICKUP, delivery_address="Private Addr 2", delivery_latitude=Decimal("12.980000"), delivery_longitude=Decimal("77.607000"), subtotal=Decimal("220.00"), delivery_fee=Decimal("40.00"), total=Decimal("260.00"), idempotency_key=f"b2-{uuid.uuid4().hex}", created_at=now - timedelta(minutes=4))
        db.add_all([o1, o2])
        db.flush()
        db.add_all([
            Payment(order_id=o1.id, payment_provider="sandbox_local", provider_transaction_id=f"tx-{uuid.uuid4().hex}", amount=Decimal("240.00"), payment_status=PaymentStatus.SUCCESSFUL),
            Payment(order_id=o2.id, payment_provider="sandbox_local", provider_transaction_id=f"tx-{uuid.uuid4().hex}", amount=Decimal("260.00"), payment_status=PaymentStatus.SUCCESSFUL),
        ])
        db.commit()

        redis.seed_rider(rp.id, 12.9710, 77.5940, now.timestamp())

        def _hdr(u: User) -> dict[str, str]:
            tok, _ = create_access_token(u.id, u.role, settings)
            return {"Authorization": f"Bearer {tok}"}

        yield {
            "client": TestClient(app),
            "sf": sf,
            "redis": redis,
            "settings": settings,
            "now": now,
            "users": {"c1": c1, "c2": c2, "own1": own1, "own2": own2, "rid": rid_u, "other_rid": other_rid_u, "adm": adm},
            "headers": {"c1": _hdr(c1), "c2": _hdr(c2), "own1": _hdr(own1), "own2": _hdr(own2), "rid": _hdr(rid_u), "other_rid": _hdr(other_rid_u), "adm": _hdr(adm)},
            "rp": rp,
            "other_rp": other_rp,
            "rest1": rest1,
            "rest2": rest2,
            "o1": o1,
            "o2": o2,
        }
    engine.dispose()


def test_batch_eligibility_compatibility_and_route_ordering(batch_env: dict) -> None:
    """Tests 1–10: Compatibility, distance limits, unpaid/cancelled/assigned exclusions, route ordering."""
    sf, settings, now = batch_env["sf"], batch_env["settings"], batch_env["now"]

    with sf() as db:
        o1 = db.get(Order, batch_env["o1"].id)
        o2 = db.get(Order, batch_env["o2"].id)
        _ = (o1.restaurant, o2.restaurant, o1.payments, o2.payments)

        assert check_order_batch_eligibility(o1)[0] is True
        assert are_orders_geo_compatible(o1, o2, settings)[0] is True

        # Pickup distance limit exceeded
        tight_pickup = settings.model_copy(update={"batch_max_pickup_distance_km": 0.05})
        assert are_orders_geo_compatible(o1, o2, tight_pickup)[0] is False

        # Delivery distance limit exceeded
        tight_deliv = settings.model_copy(update={"batch_max_delivery_distance_km": 0.05})
        assert are_orders_geo_compatible(o1, o2, tight_deliv)[0] is False

        # Route ordering: every pickup strictly precedes its delivery
        route = build_greedy_batch_route(rider_lat=12.9710, rider_lng=77.5940, orders=[o1, o2], settings=settings, now=now)
        assert route is not None
        assert route["pickup_seq"][o1.id] < route["delivery_seq"][o1.id]
        assert route["pickup_seq"][o2.id] < route["delivery_seq"][o2.id]

        # Max route distance respected
        tight_route = settings.model_copy(update={"batch_max_route_distance_km": 0.1})
        assert build_greedy_batch_route(rider_lat=12.9710, rider_lng=77.5940, orders=[o1, o2], settings=tight_route, now=now) is None

        # Unpaid, cancelled, assigned excluded
        o_unpaid = Order(customer_user_id=o1.customer_user_id, restaurant_id=o1.restaurant_id, order_status=OrderStatus.READY_FOR_PICKUP, delivery_address="X", delivery_latitude=Decimal("12.978"), delivery_longitude=Decimal("77.605"), subtotal=Decimal("100"), delivery_fee=Decimal("40"), total=Decimal("140"), idempotency_key=f"u-{uuid.uuid4().hex}")
        o_unpaid.restaurant = o1.restaurant
        o_unpaid.payments = []
        assert check_order_batch_eligibility(o_unpaid) == (False, "payment_not_successful")

        o_canc = Order(customer_user_id=o1.customer_user_id, restaurant_id=o1.restaurant_id, order_status=OrderStatus.CANCELLED, delivery_address="X", delivery_latitude=Decimal("12.978"), delivery_longitude=Decimal("77.605"), subtotal=Decimal("100"), delivery_fee=Decimal("40"), total=Decimal("140"), idempotency_key=f"c-{uuid.uuid4().hex}")
        assert check_order_batch_eligibility(o_canc) == (False, "order_cancelled")


def test_batch_creation_stale_and_capacity_filters_and_db_uniqueness(batch_env: dict) -> None:
    """Tests 7–8, 11–12, 21, 24: Stale GPS/capacity excluded, DB prevents duplicate active membership, disabled flag preserves single-order dispatch."""
    sf, redis, settings, now = batch_env["sf"], batch_env["redis"], batch_env["settings"], batch_env["now"]

    # Stale GPS rider excluded
    redis.seed_rider(batch_env["rp"].id, 12.9710, 77.5940, (now - timedelta(seconds=120)).timestamp())
    with sf() as db:
        assert try_create_and_assign_batch(db, redis, trigger_order_id=batch_env["o1"].id, settings=settings, now=now) is None

    # Restore fresh GPS, but reduce rider capacity to 1 -> excluded from 2-order batch
    redis.seed_rider(batch_env["rp"].id, 12.9710, 77.5940, now.timestamp())
    with sf() as db:
        rp = db.get(RiderProfile, batch_env["rp"].id)
        rp.max_order_capacity = 1
        db.commit()
    with sf() as db:
        assert try_create_and_assign_batch(db, redis, trigger_order_id=batch_env["o1"].id, settings=settings, now=now) is None

    # Disabled flag preserves single-order dispatch
    disabled_cfg = settings.model_copy(update={"batching_enabled": False})
    with sf() as db:
        res_single = process_dispatch_job(
            db,
            redis,
            job={"order_id": str(batch_env["o1"].id), "event_id": f"single-{uuid.uuid4().hex}", "event_type": "order_ready"},
            settings=disabled_cfg,
            now=now,
        )
        assert res_single["outcome"] == "offer_created"

    # Restore capacity=2 & clear pending offer -> batch succeeds
    with sf() as db:
        db.execute(delete(DispatchOffer))
        rp = db.get(RiderProfile, batch_env["rp"].id)
        rp.max_order_capacity = 2
        db.commit()
    with sf() as db:
        res_batch = try_create_and_assign_batch(db, redis, trigger_order_id=batch_env["o1"].id, settings=settings, now=now)
        assert res_batch is not None
        assert res_batch["outcome"] == "batch_created"
        batch_id = uuid.UUID(res_batch["batch_id"])

    # Duplicate queue event cannot create a second batch
    with sf() as db:
        assert try_create_and_assign_batch(db, redis, trigger_order_id=batch_env["o1"].id, settings=settings, now=now) is None

    # DB partial unique index forbids same order in two active batches
    with sf() as db:
        b2 = DispatchBatch(rider_id=batch_env["rp"].id, batch_status=BatchStatus.ASSIGNED, max_capacity=2, current_order_count=1)
        db.add(b2)
        db.flush()
        db.add(DispatchBatchOrder(batch_id=b2.id, order_id=batch_env["o1"].id, stop_sequence=1, pickup_sequence=1, delivery_sequence=2, is_active=True))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        assert batch_id is not None


def test_batch_lifecycle_cancellation_tracking_and_authorization(batch_env: dict) -> None:
    """Tests 16–20, 23: Lifecycle, cancel preserves other order, capacity release, privacy-safe customer/tracking/restaurant views."""
    c: TestClient = batch_env["client"]
    h = batch_env["headers"]
    sf, redis, settings, now = batch_env["sf"], batch_env["redis"], batch_env["settings"], batch_env["now"]

    with sf() as db:
        res = try_create_and_assign_batch(db, redis, trigger_order_id=batch_env["o1"].id, settings=settings, now=now)
        assert res is not None
        batch_id = res["batch_id"]
    o1_id = str(batch_env["o1"].id)
    o2_id = str(batch_env["o2"].id)

    # Rider auth
    assert c.get("/api/riders/me/batches", headers=h["rid"]).status_code == 200
    assert c.get(f"/api/riders/me/batches/{batch_id}", headers=h["other_rid"]).status_code == 403

    # Customer privacy-safe batch view (zero other customer address/order_id/PII)
    r_cust = c.get(f"/api/batches/{batch_id}", headers=h["c1"])
    assert r_cust.status_code == 200
    cust_raw = json.dumps(r_cust.json())
    assert o2_id not in cust_raw
    assert "Private Addr 2" not in cust_raw
    assert "Cust Two Secret" not in cust_raw
    assert r_cust.json()["active_order_count"] == 2

    # Restaurant scoped view (Rest A sees o1 only)
    r_rest = c.get(f"/api/batches/{batch_id}", headers=h["own1"])
    assert r_rest.status_code == 200
    rest_order_ids = [x["order_id"] for x in r_rest.json()["orders"]]
    assert rest_order_ids == [o1_id]

    # Part 9 tracking includes privacy-safe batch_info
    r_track = c.get(f"/api/orders/{o1_id}/tracking", headers=h["c1"])
    assert r_track.status_code == 200
    assert r_track.json()["batch_info"]["batch_id"] == batch_id
    assert o2_id not in json.dumps(r_track.json()["batch_info"])

    # Rider starts batch -> picks up o1 -> delivers o1 -> batch NOT completed yet while o2 active
    assert c.post(f"/api/riders/me/batches/{batch_id}/start", headers=h["rid"]).status_code == 200
    r_pu = c.post(f"/api/riders/me/batches/{batch_id}/orders/{o1_id}/picked-up", headers=h["rid"])
    assert r_pu.status_code == 200
    assert r_pu.json()["batch_status"] == "pickup_in_progress"

    r_dl = c.post(f"/api/riders/me/batches/{batch_id}/orders/{o1_id}/delivered", headers=h["rid"])
    assert r_dl.status_code == 200
    assert r_dl.json()["batch_status"] != "completed"
    assert r_dl.json()["current_order_count"] == 1

    # Capacity released by 1
    with sf() as db:
        rp = db.get(RiderProfile, batch_env["rp"].id)
        assert rp.current_active_order_count == 1
        assert rp.availability_status == RiderAvailability.AVAILABLE

    # Completing o2 finishes the batch cleanly and releases final rider capacity
    assert c.post(f"/api/riders/me/batches/{batch_id}/orders/{o2_id}/picked-up", headers=h["rid"]).status_code == 200
    r_dl2 = c.post(f"/api/riders/me/batches/{batch_id}/orders/{o2_id}/delivered", headers=h["rid"])
    assert r_dl2.status_code == 200
    assert r_dl2.json()["batch_status"] == "completed"
    assert r_dl2.json()["current_order_count"] == 0
    with sf() as db:
        rp = db.get(RiderProfile, batch_env["rp"].id)
        assert rp.current_active_order_count == 0
        assert rp.availability_status == RiderAvailability.AVAILABLE

    # Cancelling one order inside an active batch preserves the other valid order
    from app.services.batch_service import sync_batch_on_order_status_change

    with sf() as db:
        b_cancel = DispatchBatch(rider_id=batch_env["rp"].id, batch_status=BatchStatus.ASSIGNED, max_capacity=2, current_order_count=2)
        db.add(b_cancel)
        db.flush()
        db.add_all([
            DispatchBatchOrder(batch_id=b_cancel.id, order_id=batch_env["o1"].id, stop_sequence=1, pickup_sequence=1, delivery_sequence=3, is_active=True),
            DispatchBatchOrder(batch_id=b_cancel.id, order_id=batch_env["o2"].id, stop_sequence=2, pickup_sequence=2, delivery_sequence=4, is_active=True),
        ])
        db.commit()
        bc_id = b_cancel.id

    with sf() as db:
        sync_batch_on_order_status_change(db, order_id=batch_env["o1"].id, new_status=OrderStatus.CANCELLED, now=now)
        db.commit()
        b_after = db.get(DispatchBatch, bc_id)
        assert b_after is not None
        assert b_after.current_order_count == 1
        assert b_after.batch_status == BatchStatus.ASSIGNED


@pytest.mark.integration
def test_live_pg_concurrent_batch_creation_no_double_assignment() -> None:
    """Tests 13–14: Real PostgreSQL + Memurai concurrent batch creation assigns orders exactly once within rider capacity."""
    base = get_settings()
    if not base.database_url.startswith("postgresql"):
        pytest.skip("DATABASE_URL is not PostgreSQL; skipping live Part 11 concurrency test.")

    engine = create_engine(base.database_url, pool_size=8, max_overflow=8, pool_pre_ping=True, connect_args={"connect_timeout": 2})
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        engine.dispose()
        pytest.skip(f"Live PostgreSQL unavailable: {type(exc).__name__}")

    try:
        redis = Redis.from_url(base.redis_url, decode_responses=True, socket_connect_timeout=1.5, socket_timeout=2.0)
        redis.ping()
    except Exception as exc:
        engine.dispose()
        pytest.skip(f"Live Memurai/Redis unavailable: {type(exc).__name__}")

    sf = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    now = datetime.now(timezone.utc)
    cfg = base.model_copy(update={
        "batching_enabled": True,
        "batch_max_orders": 2,
        "batch_max_pickup_distance_km": 2.0,
        "batch_max_delivery_distance_km": 3.0,
        "batch_max_route_distance_km": 15.0,
        "tracking_channel_prefix": f"test:p11:{uuid.uuid4().hex[:8]}:",
    })
    created: dict[str, list[uuid.UUID]] = {"users": [], "orders": [], "rests": [], "rps": [], "batches": []}

    try:
        suf = uuid.uuid4().hex[:8]
        with sf() as db:
            c1 = User(full_name="P11 C1", email=f"p11-c1-{suf}@example.com", phone_number=f"+913{suf[:7]}01", password_hash=hash_password("Pass1234!"), role=UserRole.CUSTOMER, account_status=AccountStatus.ACTIVE)
            c2 = User(full_name="P11 C2", email=f"p11-c2-{suf}@example.com", phone_number=f"+913{suf[:7]}02", password_hash=hash_password("Pass1234!"), role=UserRole.CUSTOMER, account_status=AccountStatus.ACTIVE)
            ow = User(full_name="P11 O", email=f"p11-ow-{suf}@example.com", phone_number=f"+913{suf[:7]}03", password_hash=hash_password("Pass1234!"), role=UserRole.RESTAURANT, account_status=AccountStatus.ACTIVE)
            ru = User(full_name="P11 R", email=f"p11-ru-{suf}@example.com", phone_number=f"+913{suf[:7]}04", password_hash=hash_password("Pass1234!"), role=UserRole.RIDER, account_status=AccountStatus.ACTIVE)
            db.add_all([c1, c2, ow, ru])
            db.flush()
            rp = RiderProfile(user_id=ru.id, vehicle_type=VehicleType.MOTORCYCLE, availability_status=RiderAvailability.AVAILABLE, max_order_capacity=2, current_active_order_count=0)
            rest = Restaurant(owner_user_id=ow.id, name=f"P11 Rest {suf}", address="Indiranagar", latitude=Decimal("12.971600"), longitude=Decimal("77.594600"), operating_status=RestaurantOperatingStatus.OPEN)
            db.add_all([rp, rest])
            db.flush()
            o1 = Order(customer_user_id=c1.id, restaurant_id=rest.id, order_status=OrderStatus.READY_FOR_PICKUP, delivery_address="D1", delivery_latitude=Decimal("12.975000"), delivery_longitude=Decimal("77.598000"), subtotal=Decimal("100.00"), delivery_fee=Decimal("40.00"), total=Decimal("140.00"), idempotency_key=f"p11-o1-{suf}")
            o2 = Order(customer_user_id=c2.id, restaurant_id=rest.id, order_status=OrderStatus.READY_FOR_PICKUP, delivery_address="D2", delivery_latitude=Decimal("12.976000"), delivery_longitude=Decimal("77.599000"), subtotal=Decimal("100.00"), delivery_fee=Decimal("40.00"), total=Decimal("140.00"), idempotency_key=f"p11-o2-{suf}")
            db.add_all([o1, o2])
            db.flush()
            db.add_all([
                Payment(order_id=o1.id, payment_provider="sandbox_local", provider_transaction_id=f"p11tx1-{suf}", amount=Decimal("140.00"), payment_status=PaymentStatus.SUCCESSFUL),
                Payment(order_id=o2.id, payment_provider="sandbox_local", provider_transaction_id=f"p11tx2-{suf}", amount=Decimal("140.00"), payment_status=PaymentStatus.SUCCESSFUL),
            ])
            db.commit()
            created["users"] = [c1.id, c2.id, ow.id, ru.id]
            created["rps"] = [rp.id]
            created["rests"] = [rest.id]
            created["orders"] = [o1.id, o2.id]

        # Seed isolated rider in live Memurai GEO
        rid_str = str(created["rps"][0])
        redis.geoadd(RIDER_GEO_KEY, (77.5945, 12.9715, rid_str))
        redis.hset(RIDER_LAST_SEEN_KEY, rid_str, str(now.timestamp()))
        redis.hset(_meta_key(rid_str), mapping={"rider_id": rid_str, "lat": "12.9715", "lng": "77.5945", "recorded_at": now.isoformat(), "last_seen_ts": str(now.timestamp())})

        barrier = threading.Barrier(2)

        def _worker(trigger_oid: uuid.UUID):
            with sf() as wdb:
                barrier.wait(timeout=5)
                return try_create_and_assign_batch(wdb, redis, trigger_order_id=trigger_oid, settings=cfg, now=now)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker, created["orders"][0])
            f2 = pool.submit(_worker, created["orders"][1])
            results = [f1.result(), f2.result()]

        wins = [r for r in results if r is not None and r["outcome"] == "batch_created"]
        assert len(wins) == 1
        created["batches"] = [uuid.UUID(wins[0]["batch_id"])]

        with sf() as db:
            rp_after = db.get(RiderProfile, created["rps"][0])
            assert rp_after is not None and rp_after.current_active_order_count == 2
            assert rp_after.availability_status == RiderAvailability.BUSY
            members = db.scalars(select(DispatchBatchOrder).where(DispatchBatchOrder.order_id.in_(created["orders"]), DispatchBatchOrder.is_active.is_(True))).all()
            assert len(members) == 2
    finally:
        try:
            for k in redis.keys(f"{cfg.tracking_channel_prefix}*"):
                redis.delete(k)
            for rp_id in created["rps"]:
                redis.zrem(RIDER_GEO_KEY, str(rp_id))
                redis.hdel(RIDER_LAST_SEEN_KEY, str(rp_id))
                redis.delete(_meta_key(rp_id))
        except Exception:
            pass
        redis.close()
        with sf() as db:
            if created["orders"]:
                db.execute(delete(DispatchOutboxEvent).where(DispatchOutboxEvent.aggregate_id.in_(created["orders"])))
                db.execute(delete(OrderStatusHistory).where(OrderStatusHistory.order_id.in_(created["orders"])))
                db.execute(delete(Payment).where(Payment.order_id.in_(created["orders"])))
                db.execute(delete(DispatchBatchOrder).where(DispatchBatchOrder.order_id.in_(created["orders"])))
                db.execute(delete(Order).where(Order.id.in_(created["orders"])))
            if created["batches"]:
                db.execute(delete(DispatchBatch).where(DispatchBatch.id.in_(created["batches"])))
            if created["rests"]:
                db.execute(delete(Restaurant).where(Restaurant.id.in_(created["rests"])))
            if created["rps"]:
                db.execute(delete(RiderProfile).where(RiderProfile.id.in_(created["rps"])))
            if created["users"]:
                db.execute(delete(User).where(User.id.in_(created["users"])))
            db.commit()
        engine.dispose()
