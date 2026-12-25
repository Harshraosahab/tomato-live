"""Comprehensive Part 9 tests: SSE tracking, authorization, Pub/Sub + Stream replay, ETA, and live integration."""

import asyncio
import json
import math
import queue
import threading
import time
import uuid
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import create_engine, delete, event, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config.settings import Settings, get_settings
from app.core.security import create_access_token, hash_password
from app.database.redis import get_redis
from app.database.session import get_db
from app.main import create_app
from app.models import (
    AccountStatus,
    Base,
    DispatchOffer,
    DispatchOutboxEvent,
    ExternalOrderStatus,
    Order,
    OrderStatus,
    OrderStatusHistory,
    Payment,
    PaymentStatus,
    Restaurant,
    RestaurantOperatingStatus,
    RiderAvailability,
    RiderLocation,
    RiderProfile,
    User,
    UserRole,
    VehicleType,
)
from app.schemas.rider import RiderLocationUpdateRequest
from app.services.dispatch_outbox_service import (
    TRACKING_OUTBOX_AGGREGATE_TYPE,
    publish_pending_outbox_events,
)
from app.services.eta_service import calculate_order_eta, haversine_distance_km
from app.services.rider_location_service import (
    RIDER_GEO_KEY,
    RIDER_LAST_SEEN_KEY,
    _meta_key,
    record_rider_location,
)
from app.services.tracking_event_service import (
    build_tracking_snapshot,
    publish_tracking_event,
    replay_events_since,
    should_publish_rider_location,
    tracking_channel_name,
    tracking_stream_key,
)
from app.websocket.sse import stream_order_tracking_events


def _parse_sse_frames(raw_text: str) -> list[dict]:
    """Parse SSE text into structured frames (comments excluded)."""
    frames = []
    for block in raw_text.replace("\r\n", "\n").split("\n\n"):
        if not block.strip():
            continue
        frame: dict = {"id": None, "event": "message", "data": None, "retry": None}
        data_lines = []
        for line in block.split("\n"):
            if line.startswith(":"):
                continue
            if ":" not in line:
                continue
            field, value = line.split(":", 1)
            value = value.lstrip(" ")
            if field == "id":
                frame["id"] = value
            elif field == "event":
                frame["event"] = value
            elif field == "data":
                data_lines.append(value)
            elif field == "retry":
                frame["retry"] = int(value)
        if data_lines:
            joined = "\n".join(data_lines)
            try:
                frame["data"] = json.loads(joined)
            except ValueError:
                frame["data"] = joined
            frames.append(frame)
        elif frame["retry"] is not None:
            frames.append(frame)
    return frames


class FakePubSub:
    def __init__(self, broker: "InMemoryTrackingRedis", channel: str | None = None) -> None:
        self._broker = broker
        self.channel = channel
        self.q: queue.Queue = queue.Queue()
        self.unsubscribed: list[str] = []
        self.closed = False

    def subscribe(self, channel: str) -> None:
        self.channel = channel
        self._broker.subscribe(channel, self)

    def get_message(self, ignore_subscribe_messages: bool = True, timeout: float = 0.5):
        del ignore_subscribe_messages
        if self._broker.fail_on_get_message:
            raise RedisConnectionError("Simulated Redis read drop")
        try:
            return self.q.get(timeout=min(timeout, 0.05))
        except queue.Empty:
            return None

    def unsubscribe(self, channel: str) -> None:
        self.unsubscribed.append(channel)
        self._broker.unsubscribe(channel, self)

    def close(self) -> None:
        self.closed = True


class InMemoryTrackingRedis:
    """Thread-safe in-memory Redis fake supporting GEO, Hashes, KV, Streams, and Pub/Sub."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.geo: dict[str, dict[str, tuple[float, float]]] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.kv: dict[str, str] = {}
        self.streams: dict[str, list[tuple[str, dict[str, str]]]] = {}
        self._seq: dict[str, int] = {}
        self.subscribers: dict[str, list[FakePubSub]] = {}
        self.created_pubsubs: list[FakePubSub] = []
        self.fail_on_subscribe = False
        self.fail_on_get_message = False
        self.fail_on_publish = False

    def subscribe(self, channel: str, sub: FakePubSub) -> None:
        with self._lock:
            self.subscribers.setdefault(channel, []).append(sub)

    def unsubscribe(self, channel: str, sub: FakePubSub) -> None:
        with self._lock:
            subs = self.subscribers.get(channel, [])
            if sub in subs:
                subs.remove(sub)

    def pubsub(self, ignore_subscribe_messages: bool = True) -> FakePubSub:
        del ignore_subscribe_messages
        if self.fail_on_subscribe:
            raise RedisConnectionError("Simulated Redis subscribe outage")
        ps = FakePubSub(self)
        with self._lock:
            self.created_pubsubs.append(ps)
        return ps

    def publish(self, channel: str, message: str) -> int:
        if self.fail_on_publish:
            raise RedisConnectionError("Simulated Redis publish failure")
        with self._lock:
            subs = list(self.subscribers.get(channel, []))
        for sub in subs:
            sub.q.put({"type": "message", "channel": channel, "data": message})
        return len(subs)

    def get(self, key: str) -> str | None:
        with self._lock:
            return self.kv.get(str(key))

    def set(self, key: str, value: str, ex: int | None = None, nx: bool = False) -> bool:
        del ex
        with self._lock:
            k = str(key)
            if nx and k in self.kv:
                return False
            self.kv[k] = str(value)
            return True

    def expire(self, key: str, seconds: int) -> bool:
        del key, seconds
        return True

    def delete(self, key: str) -> int:
        with self._lock:
            existed = key in self.kv or key in self.hashes or key in self.geo or key in self.streams
            self.kv.pop(key, None)
            self.hashes.pop(key, None)
            self.geo.pop(key, None)
            self.streams.pop(key, None)
            return 1 if existed else 0

    def xadd(self, name: str, fields: dict[str, str], maxlen: int | None = None, approximate: bool = True) -> str:
        del maxlen, approximate
        with self._lock:
            seq = self._seq.get(name, 0) + 1
            self._seq[name] = seq
            msg_id = f"{int(time.time() * 1000)}-{seq}"
            self.streams.setdefault(name, []).append((msg_id, {str(k): str(v) for k, v in fields.items()}))
            return msg_id

    def xrange(self, name: str, min: str = "-", max: str = "+", count: int | None = None):
        exclusive = min.startswith("(")
        min_id = min[1:] if exclusive else min

        def _parse(sid: str) -> tuple[int, int]:
            p = sid.split("-", 1)
            return int(p[0]), int(p[1]) if len(p) > 1 else 0

        with self._lock:
            entries = list(self.streams.get(name, []))
        out = []
        for sid, fields in entries:
            if min_id != "-":
                if exclusive and _parse(sid) <= _parse(min_id):
                    continue
                if not exclusive and _parse(sid) < _parse(min_id):
                    continue
            if max != "+" and _parse(sid) > _parse(max):
                continue
            out.append((sid, dict(fields)))
            if count is not None and len(out) >= count:
                break
        return out

    def xrevrange(self, name: str, max: str = "+", min: str = "-", count: int | None = None):
        del max, min
        with self._lock:
            entries = list(reversed(self.streams.get(name, [])))
        if count is not None:
            entries = entries[:count]
        return [(sid, dict(fields)) for sid, fields in entries]

    def xgroup_create(self, *args, **kwargs) -> None:
        return None

    # GEO + Hash helpers (for Part 6 rider_location_service)
    def geoadd(self, key: str, values: tuple[float, float, str]) -> int:
        lng, lat, member = values
        with self._lock:
            self.geo.setdefault(key, {})[str(member)] = (float(lng), float(lat))
        return 1

    def geopos(self, key: str, member: str):
        with self._lock:
            pos = self.geo.get(key, {}).get(str(member))
        return [pos] if pos else [None]

    def zrem(self, key: str, member: str) -> int:
        with self._lock:
            return 1 if self.geo.get(key, {}).pop(str(member), None) is not None else 0

    def hset(self, key: str, field: str | None = None, value: str | None = None, mapping: dict[str, str] | None = None) -> int:
        with self._lock:
            target = self.hashes.setdefault(key, {})
            if mapping:
                target.update({str(k): str(v) for k, v in mapping.items()})
            elif field is not None and value is not None:
                target[str(field)] = str(value)
        return 1

    def hget(self, key: str, field: str) -> str | None:
        with self._lock:
            return self.hashes.get(key, {}).get(str(field))

    def hmget(self, key: str, fields: list[str]) -> list[str | None]:
        with self._lock:
            h = self.hashes.get(key, {})
            return [h.get(str(f)) for f in fields]

    def hgetall(self, key: str) -> dict[str, str]:
        with self._lock:
            return dict(self.hashes.get(key, {}))

    def hdel(self, key: str, field: str) -> int:
        with self._lock:
            return 1 if self.hashes.get(key, {}).pop(str(field), None) is not None else 0

    def ttl(self, key: str) -> int:
        del key
        return 300

    def pipeline(self, transaction: bool = True):
        del transaction
        target = self

        class _Pipe:
            def __init__(self) -> None:
                self._ops: list = []

            def __getattr__(self, name: str):
                def _queued(*args, **kwargs):
                    self._ops.append((name, args, kwargs))
                    return self

                return _queued

            def execute(self):
                return [getattr(target, n)(*a, **kw) for n, a, kw in self._ops]

        return _Pipe()


@pytest.fixture
def tracking_env(tmp_path: Path) -> Generator[dict, None, None]:
    db_file = tmp_path / "tracking_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_conn, _record) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    fake_redis = InMemoryTrackingRedis()

    settings = Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="test",
        DEBUG=False,
        DATABASE_URL=f"sqlite:///{db_file.as_posix()}",
        REDIS_URL="redis://localhost:6379/15",
        JWT_SECRET_KEY="part9-test-only-jwt-secret-key-with-sufficient-entropy",
        JWT_ALGORITHM="HS256",
        ACCESS_TOKEN_EXPIRE_MINUTES=30,
        CORS_ORIGINS="http://localhost:5173",
        ETA_AVERAGE_SPEED_KMH=30.0,
        TRACKING_SSE_HEARTBEAT_SECONDS=1.0,
        TRACKING_CHANNEL_PREFIX=f"test:tracking:{uuid.uuid4().hex[:8]}:",
    )

    app = create_app(settings=settings)
    closed_session_flags: list[bool] = []

    def _override_get_db() -> Generator[Session, None, None]:
        db = session_factory()
        orig_close = db.close

        def _tracked_close() -> None:
            closed_session_flags.append(True)
            orig_close()

        db.close = _tracked_close  # type: ignore[method-assign]
        try:
            yield db
        finally:
            orig_close()

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_redis] = lambda: fake_redis

    with session_factory() as db:
        customer = User(
            full_name="Alice Customer SecretName",
            email="alice.secret@example.com",
            phone_number="+919999900001",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        other_customer = User(
            full_name="Bob Other",
            email="bob.other@example.com",
            phone_number="+919999900002",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        owner = User(
            full_name="Owner One",
            email="owner.secret@example.com",
            phone_number="+919999900003",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RESTAURANT,
            account_status=AccountStatus.ACTIVE,
        )
        other_owner = User(
            full_name="Owner Two",
            email="owner2@example.com",
            phone_number="+919999900004",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RESTAURANT,
            account_status=AccountStatus.ACTIVE,
        )
        rider_user = User(
            full_name="Charlie Rider SecretName",
            email="charlie.rider.secret@example.com",
            phone_number="+919999900005",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        other_rider_user = User(
            full_name="Dan OtherRider",
            email="dan.rider@example.com",
            phone_number="+919999900006",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        admin_user = User(
            full_name="Admin User",
            email="admin@example.com",
            phone_number="+919999900007",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.ADMIN,
            account_status=AccountStatus.ACTIVE,
        )
        db.add_all([customer, other_customer, owner, other_owner, rider_user, other_rider_user, admin_user])
        db.flush()

        rider_profile = RiderProfile(
            user_id=rider_user.id,
            vehicle_type=VehicleType.MOTORCYCLE,
            availability_status=RiderAvailability.BUSY,
            current_active_order_count=1,
            max_order_capacity=2,
        )
        other_rider_profile = RiderProfile(
            user_id=other_rider_user.id,
            vehicle_type=VehicleType.SCOOTER,
            availability_status=RiderAvailability.AVAILABLE,
        )
        db.add_all([rider_profile, other_rider_profile])
        db.flush()

        restaurant = Restaurant(
            owner_user_id=owner.id,
            name="Spice Hub",
            address="MG Road, Bengaluru",
            latitude=Decimal("12.971600"),
            longitude=Decimal("77.594600"),
            operating_status=RestaurantOperatingStatus.OPEN,
        )
        db.add(restaurant)
        db.flush()

        order = Order(
            customer_user_id=customer.id,
            restaurant_id=restaurant.id,
            assigned_rider_id=rider_profile.id,
            order_status=OrderStatus.ASSIGNED,
            delivery_address="Indiranagar 100ft Rd",
            delivery_latitude=Decimal("12.978400"),
            delivery_longitude=Decimal("77.640800"),
            subtotal=Decimal("250.00"),
            delivery_fee=Decimal("40.00"),
            total=Decimal("290.00"),
            idempotency_key=f"idem-p9-{uuid.uuid4().hex}",
        )
        db.add(order)
        db.flush()

        db.add(
            Payment(
                order_id=order.id,
                payment_provider="sandbox_local",
                provider_transaction_id=f"tx-{uuid.uuid4().hex}",
                amount=Decimal("290.00"),
                payment_status=PaymentStatus.SUCCESSFUL,
            )
        )
        db.add(
            OrderStatusHistory(
                order_id=order.id,
                previous_status=OrderStatus.READY_FOR_PICKUP,
                new_status=OrderStatus.ASSIGNED,
                changed_by_user_id=rider_user.id,
            )
        )
        db.commit()

        data = {
            "app": app,
            "client": TestClient(app),
            "db_factory": session_factory,
            "redis": fake_redis,
            "settings": settings,
            "closed_flags": closed_session_flags,
            "customer": customer,
            "other_customer": other_customer,
            "owner": owner,
            "other_owner": other_owner,
            "rider_user": rider_user,
            "other_rider_user": other_rider_user,
            "admin_user": admin_user,
            "rider_profile": rider_profile,
            "restaurant": restaurant,
            "order": order,
        }

    def _tok(user: User) -> dict[str, str]:
        token, _ = create_access_token(user.id, user.role, settings)
        return {"Authorization": f"Bearer {token}"}

    data["headers"] = {
        "customer": _tok(customer),
        "other_customer": _tok(other_customer),
        "owner": _tok(owner),
        "other_owner": _tok(other_owner),
        "rider": _tok(rider_user),
        "other_rider": _tok(other_rider_user),
        "admin": _tok(admin_user),
    }

    yield data
    engine.dispose()


def test_tracking_authorization_matrix(tracking_env: dict) -> None:
    """Scenarios 1–4: Auth matrix for snapshot & SSE endpoints."""
    client: TestClient = tracking_env["client"]
    oid = tracking_env["order"].id
    h = tracking_env["headers"]

    # 4. Unauthenticated rejected (401)
    assert client.get(f"/api/orders/{oid}/tracking").status_code == 401
    assert client.get(f"/api/orders/{oid}/track").status_code == 401

    # 1. Authorized customer
    r_cust = client.get(f"/api/orders/{oid}/tracking", headers=h["customer"])
    assert r_cust.status_code == 200
    assert r_cust.json()["order_id"] == str(oid)

    # 2. Other customer denied (404 to prevent existence leak)
    assert client.get(f"/api/orders/{oid}/tracking", headers=h["other_customer"]).status_code == 404
    assert client.get(f"/api/orders/{oid}/track", headers=h["other_customer"]).status_code == 404

    # 3. Restaurant owner allowed, other restaurant denied (404), assigned rider allowed, other rider denied (403), admin allowed
    assert client.get(f"/api/orders/{oid}/tracking", headers=h["owner"]).status_code == 200
    assert client.get(f"/api/orders/{oid}/tracking", headers=h["other_owner"]).status_code == 404
    assert client.get(f"/api/orders/{oid}/tracking", headers=h["rider"]).status_code == 200
    assert client.get(f"/api/orders/{oid}/tracking", headers=h["other_rider"]).status_code == 403
    assert client.get(f"/api/orders/{oid}/tracking", headers=h["admin"]).status_code == 200


def test_tracking_snapshot_content_and_no_pii_leak(tracking_env: dict) -> None:
    """Scenarios 5 & 15: Accurate initial snapshot with zero sensitive customer/rider PII."""
    client: TestClient = tracking_env["client"]
    oid = tracking_env["order"].id
    resp = client.get(f"/api/orders/{oid}/tracking", headers=tracking_env["headers"]["customer"])
    assert resp.status_code == 200
    body = resp.json()

    assert body["order_status"] == "assigned"
    assert body["external_status"] == ExternalOrderStatus.READY.value
    assert body["restaurant"]["name"] == "Spice Hub"
    assert body["assigned_rider"]["rider_id"] == str(tracking_env["rider_profile"].id)
    assert body["assigned_rider"]["vehicle_type"] == "motorcycle"
    assert body["location_available"] is False
    assert body["eta"] is None
    assert len(body["status_history"]) == 1
    assert body["is_terminal"] is False

    serialized = json.dumps(body)
    for secret in (
        "alice.secret@example.com",
        "charlie.rider.secret@example.com",
        "owner.secret@example.com",
        "+919999900001",
        "+919999900005",
        "SecretName",
        "password_hash",
    ):
        assert secret not in serialized


def test_eta_calculation_recalculation_and_stale_handling(tracking_env: dict) -> None:
    """Scenarios 8 & 9: Haversine ETA math, leg switch, missing/stale GPS handling."""
    settings: Settings = tracking_env["settings"]
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)

    with tracking_env["db_factory"]() as db:
        order = db.get(Order, tracking_env["order"].id)
        assert order is not None

        # Missing location -> None
        assert calculate_order_eta(order, None, settings=settings, now=now) is None

        # Stale location -> None
        stale_loc = {"lat": 12.96, "lng": 77.59, "location_fresh": False, "is_stale": True}
        assert calculate_order_eta(order, stale_loc, settings=settings, now=now) is None

        # Fresh location when ASSIGNED targets restaurant
        fresh_loc = {"lat": 12.9616, "lng": 77.5946, "location_fresh": True}
        eta_pickup = calculate_order_eta(order, fresh_loc, settings=settings, now=now)
        assert eta_pickup is not None
        assert eta_pickup["destination_type"] == "restaurant"
        assert eta_pickup["is_approximate"] is True
        assert eta_pickup["method"] == "haversine_straight_line_estimate"
        expected_km = haversine_distance_km(12.9616, 77.5946, 12.9716, 77.5946)
        assert eta_pickup["distance_km"] == round(expected_km, 2)
        assert eta_pickup["estimated_minutes"] == max(1, math.ceil((expected_km / 30.0) * 60.0))

        # Switching order to PICKED_UP targets customer destination
        order.order_status = OrderStatus.PICKED_UP
        eta_drop = calculate_order_eta(order, fresh_loc, settings=settings, now=now)
        assert eta_drop is not None
        assert eta_drop["destination_type"] == "customer"
        expected_drop_km = haversine_distance_km(12.9616, 77.5946, 12.9784, 77.6408)
        assert eta_drop["distance_km"] == round(expected_drop_km, 2)
        assert eta_drop["estimated_minutes"] > eta_pickup["estimated_minutes"]

        # Terminal order returns None
        order.order_status = OrderStatus.DELIVERED
        assert calculate_order_eta(order, fresh_loc, settings=settings, now=now) is None


def test_order_status_and_location_updates_publish_events_and_suppress_duplicates(tracking_env: dict) -> None:
    """Scenarios 6, 7, 14: Status transitions + GPS updates emit SSE events; unchanged coords suppressed."""
    client: TestClient = tracking_env["client"]
    db_factory = tracking_env["db_factory"]
    redis: InMemoryTrackingRedis = tracking_env["redis"]
    settings: Settings = tracking_env["settings"]
    oid = tracking_env["order"].id
    rider_user: User = tracking_env["rider_user"]
    rider_profile: RiderProfile = tracking_env["rider_profile"]
    stream_key = tracking_stream_key(oid, settings)

    # First GPS ping publishes rider_location_updated + eta_updated
    with db_factory() as db:
        record_rider_location(
            db,
            redis,
            rider_profile=rider_profile,
            target_user=rider_user,
            payload=RiderLocationUpdateRequest(lat=12.965, lng=77.595, accuracy=10.0),
            settings=settings,
        )
    entries_1 = redis.xrange(stream_key)
    types_1 = [e[1]["event_type"] for e in entries_1]
    assert "rider_location_updated" in types_1
    assert "eta_updated" in types_1

    # Duplicate unchanged coords suppressed
    count_before = len(entries_1)
    with db_factory() as db:
        record_rider_location(
            db,
            redis,
            rider_profile=rider_profile,
            target_user=rider_user,
            payload=RiderLocationUpdateRequest(lat=12.965, lng=77.595, accuracy=10.0),
            settings=settings,
        )
    assert len(redis.xrange(stream_key)) == count_before
    assert should_publish_rider_location(redis, rider_id=rider_profile.id, lat=12.965, lng=77.595, settings=settings) is False

    # Rider transitions assigned -> picked_up -> delivered via API
    r_pickup = client.post(
        f"/api/orders/{oid}/status",
        headers=tracking_env["headers"]["rider"],
        json={"status": "picked_up"},
    )
    assert r_pickup.status_code == 200
    assert r_pickup.json()["external_status"] == "PICKED_UP"

    r_deliver = client.post(
        f"/api/orders/{oid}/status",
        headers=tracking_env["headers"]["rider"],
        json={"status": "delivered"},
    )
    assert r_deliver.status_code == 200
    assert r_deliver.json()["external_status"] == "DELIVERED"

    all_events = [e[1]["event_type"] for e in redis.xrange(stream_key)]
    assert "order_status_updated" in all_events
    assert "order_delivered" in all_events

    # Verify no PII leaked in any event envelope
    raw_all = json.dumps(redis.xrange(stream_key))
    assert "alice.secret@example.com" not in raw_all
    assert "charlie.rider.secret@example.com" not in raw_all


def test_sse_endpoint_closes_db_session_and_streams_snapshot(tracking_env: dict) -> None:
    """Scenarios 1 & 10: Delivered terminal snapshot ends stream cleanly & DB session released before streaming."""
    client: TestClient = tracking_env["client"]
    oid = tracking_env["order"].id
    tracking_env["closed_flags"].clear()

    # Transition to cancelled so TestClient streaming request terminates cleanly after snapshot
    with tracking_env["db_factory"]() as db:
        order = db.get(Order, oid)
        order.order_status = OrderStatus.CANCELLED
        db.commit()

    resp = client.get(f"/api/orders/{oid}/track", headers=tracking_env["headers"]["customer"])
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert tracking_env["closed_flags"]  # DB session explicitly closed before streaming

    frames = _parse_sse_frames(resp.text)
    assert len(frames) == 1
    assert frames[0]["event"] == "tracking_snapshot"
    assert frames[0]["data"]["order_status"] == "cancelled"
    assert frames[0]["data"]["external_status"] == "CANCELLED"
    assert frames[0]["data"]["is_terminal"] is True


def test_sse_multiple_clients_replay_and_disconnect_cleanup(tracking_env: dict) -> None:
    """Scenarios 10, 11, 12, 14: Concurrent subscribers, Last-Event-ID replay, and Pub/Sub cleanup."""
    db_factory = tracking_env["db_factory"]
    redis: InMemoryTrackingRedis = tracking_env["redis"]
    settings: Settings = tracking_env["settings"]
    oid = tracking_env["order"].id

    with db_factory() as db:
        snapshot = build_tracking_snapshot(db, redis, order_id=oid, settings=settings)

    async def _run_concurrent_clients() -> tuple[list[str], list[str]]:
        async def _consume() -> list[str]:
            out: list[str] = []
            async for chunk in stream_order_tracking_events(
                request=None,
                redis=redis,
                order_id=oid,
                initial_snapshot=snapshot,
                settings=settings,
                heartbeat_seconds=10.0,
            ):
                out.append(chunk)
            return out

        t1 = asyncio.create_task(_consume())
        t2 = asyncio.create_task(_consume())
        await asyncio.sleep(0.06)

        publish_tracking_event(
            redis,
            order_id=oid,
            event_type="order_status_updated",
            payload={"order_status": "picked_up", "external_status": "PICKED_UP"},
            settings=settings,
        )
        publish_tracking_event(
            redis,
            order_id=oid,
            event_type="order_delivered",
            payload={"order_status": "delivered", "external_status": "DELIVERED"},
            settings=settings,
        )
        return await asyncio.gather(t1, t2)

    out1, out2 = asyncio.run(_run_concurrent_clients())
    frames1 = _parse_sse_frames("".join(out1))
    frames2 = _parse_sse_frames("".join(out2))

    assert [f["event"] for f in frames1] == ["tracking_snapshot", "order_status_updated", "order_delivered"]
    assert [f["event"] for f in frames2] == ["tracking_snapshot", "order_status_updated", "order_delivered"]

    # Every created Pub/Sub must be unsubscribed and closed on completion
    assert len(redis.created_pubsubs) == 2
    for ps in redis.created_pubsubs:
        assert ps.closed is True
        assert tracking_channel_name(oid, settings) in ps.unsubscribed

    # Scenario 12: Last-Event-ID replay strictly after first event ID
    first_id = frames1[1]["id"]
    replayed = replay_events_since(redis, order_id=oid, last_event_id=first_id, settings=settings)
    assert [e["event_type"] for e in replayed] == ["order_delivered"]

    async def _run_replay() -> list[str]:
        out: list[str] = []
        async for chunk in stream_order_tracking_events(
            request=None,
            redis=redis,
            order_id=oid,
            initial_snapshot=snapshot,
            settings=settings,
            last_event_id=first_id,
        ):
            out.append(chunk)
        return out

    replay_frames = _parse_sse_frames("".join(asyncio.run(_run_replay())))
    assert [f["event"] for f in replay_frames] == ["order_delivered"]


def test_sse_redis_disconnect_graceful_retry_and_snapshot_fallback(tracking_env: dict) -> None:
    """Scenario 13: Redis failure emits retry hint & snapshot endpoint still succeeds."""
    client: TestClient = tracking_env["client"]
    redis: InMemoryTrackingRedis = tracking_env["redis"]
    oid = tracking_env["order"].id
    settings: Settings = tracking_env["settings"]

    with tracking_env["db_factory"]() as db:
        snapshot = build_tracking_snapshot(db, redis, order_id=oid, settings=settings)

    # When XADD itself fails, publish_tracking_event returns None and does not poison dedup
    with patch.object(redis, "xadd", side_effect=RedisConnectionError("stream write down")):
        assert (
            publish_tracking_event(
                redis,
                order_id=oid,
                event_type="order_status_updated",
                payload={"order_status": "picked_up"},
                settings=settings,
            )
            is None
        )

    # When XADD succeeds but Pub/Sub push fails, envelope is returned (durably stored for replay)
    redis.fail_on_publish = True
    env_stream_only = publish_tracking_event(
        redis,
        order_id=oid,
        event_type="order_status_updated",
        payload={"order_status": "picked_up"},
        settings=settings,
    )
    assert env_stream_only is not None
    assert env_stream_only["id"]
    redis.fail_on_publish = False

    snap_resp = client.get(f"/api/orders/{oid}/tracking", headers=tracking_env["headers"]["customer"])
    assert snap_resp.status_code == 200

    # SSE stream emits retry: 3000 and ends gracefully when subscribe stays down
    redis.fail_on_subscribe = True

    async def _consume_outage() -> list[str]:
        out: list[str] = []
        async for chunk in stream_order_tracking_events(
            request=None,
            redis=redis,
            order_id=oid,
            initial_snapshot=snapshot,
            settings=settings,
            heartbeat_seconds=10.0,
        ):
            out.append(chunk)
        return out

    raw = "".join(asyncio.run(_consume_outage()))
    assert "event: tracking_snapshot" in raw
    assert "retry: 3000" in raw
    assert ": redis_unavailable" in raw
    redis.fail_on_subscribe = False


def test_order_cancelled_event_terminates_stream(tracking_env: dict) -> None:
    """Scenario 14: order_cancelled emitted post-commit and terminates live SSE stream."""
    db_factory = tracking_env["db_factory"]
    redis: InMemoryTrackingRedis = tracking_env["redis"]
    settings: Settings = tracking_env["settings"]
    oid = tracking_env["order"].id

    with db_factory() as db:
        snapshot = build_tracking_snapshot(db, redis, order_id=oid, settings=settings)

    async def _run() -> list[str]:
        async def _consume() -> list[str]:
            out: list[str] = []
            async for chunk in stream_order_tracking_events(
                request=None,
                redis=redis,
                order_id=oid,
                initial_snapshot=snapshot,
                settings=settings,
            ):
                out.append(chunk)
            return out

        task = asyncio.create_task(_consume())
        await asyncio.sleep(0.05)
        publish_tracking_event(
            redis,
            order_id=oid,
            event_type="order_cancelled",
            payload={"order_status": "cancelled", "external_status": "CANCELLED"},
            settings=settings,
        )
        return await task

    frames = _parse_sse_frames("".join(asyncio.run(_run())))
    assert [f["event"] for f in frames] == ["tracking_snapshot", "order_cancelled"]


def test_redis_outage_on_order_status_update_persists_outbox_and_recovers(tracking_env: dict) -> None:
    """Audit 1 & 3: Committed status change commits outbox atomically, releases dedup key on XADD failure, and recovers."""
    client: TestClient = tracking_env["client"]
    db_factory = tracking_env["db_factory"]
    redis: InMemoryTrackingRedis = tracking_env["redis"]
    settings: Settings = tracking_env["settings"]
    oid = tracking_env["order"].id
    stream_key = tracking_stream_key(oid, settings)

    # Simulate Redis stream write failure (XADD down) during assigned -> picked_up
    with patch.object(redis, "xadd", side_effect=RedisConnectionError("Redis stream down")):
        resp = client.post(
            f"/api/orders/{oid}/status",
            headers=tracking_env["headers"]["rider"],
            json={"status": "picked_up"},
        )
    # Committed order operation must NOT fail because tracking publication failed
    assert resp.status_code == 200
    assert resp.json()["status"] == "picked_up"
    assert resp.json()["external_status"] == "PICKED_UP"

    # Dedup key must NOT remain poisoned after XADD failure
    assert not [k for k in redis.kv if "pub_dedup:" in k]

    # Atomically committed tracking outbox row must remain PENDING
    with db_factory() as db:
        rows = db.scalars(
            select(DispatchOutboxEvent).where(
                DispatchOutboxEvent.aggregate_type == TRACKING_OUTBOX_AGGREGATE_TYPE,
                DispatchOutboxEvent.aggregate_id == oid,
            )
        ).all()
        assert len(rows) == 1
        assert rows[0].event_type == "order_status_updated"
        event_id = rows[0].event_id
        assert rows[0].status.value == "pending"

    # Redis recovers -> outbox publisher delivers the exact event_id without duplicate
    pub_res = publish_pending_outbox_events(db_factory, redis, settings=settings)
    assert pub_res["published_count"] == 1
    assert event_id in pub_res["published_event_ids"]

    entries = redis.xrange(stream_key)
    assert len(entries) == 1
    env = json.loads(entries[0][1]["envelope"])
    assert env["event_id"] == event_id
    assert env["event_type"] == "order_status_updated"
    assert env["payload"]["order_status"] == "picked_up"


def test_tracking_outbox_atomic_commit_rollback_crash_and_dedup(tracking_env: dict) -> None:
    """Final Part 9 durability proof: atomic commit, rollback, crash-after-commit recovery, and duplicate publisher idempotency."""
    from app.services.order_service import transition_order_status

    db_factory = tracking_env["db_factory"]
    redis: InMemoryTrackingRedis = tracking_env["redis"]
    settings: Settings = tracking_env["settings"]
    oid = tracking_env["order"].id
    rider_user: User = tracking_env["rider_user"]
    stream_key = tracking_stream_key(oid, settings)

    # 1. Rollback leaves NEITHER the order status change NOR the tracking outbox row committed
    with db_factory() as db:
        with patch("app.services.order_service.enqueue_outbox_event", side_effect=RuntimeError("simulated DB failure before commit")):
            with pytest.raises(RuntimeError, match="simulated DB failure"):
                transition_order_status(
                    db,
                    order_id=oid,
                    target_status=OrderStatus.PICKED_UP,
                    actor=rider_user,
                    redis=redis,
                    settings=settings,
                )
    with db_factory() as db:
        reloaded = db.get(Order, oid)
        assert reloaded is not None and reloaded.order_status == OrderStatus.ASSIGNED
        assert (
            db.scalars(
                select(DispatchOutboxEvent).where(
                    DispatchOutboxEvent.aggregate_type == TRACKING_OUTBOX_AGGREGATE_TYPE,
                    DispatchOutboxEvent.aggregate_id == oid,
                )
            ).all()
            == []
        )

    # 2. Simulated application crash RIGHT AFTER db.commit() (before any Redis call):
    #    calling transition_order_status with publish_committed_tracking_event raising SystemExit/RuntimeError
    #    proves the PENDING outbox row is ALREADY committed in PostgreSQL.
    with db_factory() as db:
        with patch(
            "app.services.order_service.publish_committed_tracking_event",
            side_effect=RuntimeError("simulated process crash post-commit"),
        ):
            with pytest.raises(RuntimeError, match="simulated process crash"):
                transition_order_status(
                    db,
                    order_id=oid,
                    target_status=OrderStatus.PICKED_UP,
                    actor=rider_user,
                    redis=redis,
                    settings=settings,
                )
    # Stream is still empty because the app "crashed" before publishing
    assert redis.xrange(stream_key) == []
    with db_factory() as db:
        reloaded = db.get(Order, oid)
        assert reloaded is not None and reloaded.order_status == OrderStatus.PICKED_UP
        pending_rows = db.scalars(
            select(DispatchOutboxEvent).where(
                DispatchOutboxEvent.aggregate_type == TRACKING_OUTBOX_AGGREGATE_TYPE,
                DispatchOutboxEvent.aggregate_id == oid,
            )
        ).all()
        assert len(pending_rows) == 1
        assert pending_rows[0].status.value == "pending"
        committed_event_id = pending_rows[0].event_id

    # 3. Worker recovers and publishes the pending event automatically
    pub1 = publish_pending_outbox_events(db_factory, redis, settings=settings)
    assert pub1["published_count"] == 1
    assert pub1["published_event_ids"] == [committed_event_id]

    # 4. Duplicate publisher execution (even if row were retried as PENDING) must NOT duplicate stream entry
    with db_factory() as db:
        row = db.scalars(
            select(DispatchOutboxEvent).where(DispatchOutboxEvent.event_id == committed_event_id)
        ).one()
        row.status = row.status.__class__.PENDING
        db.commit()
    pub2 = publish_pending_outbox_events(db_factory, redis, settings=settings)
    assert pub2["published_count"] == 1
    assert len(redis.xrange(stream_key)) == 1


def test_event_arriving_during_sse_replay_is_not_missed(tracking_env: dict) -> None:
    """Audit 2: Subscribe-before-replay captures events arriving concurrently during reconnect replay."""
    db_factory = tracking_env["db_factory"]
    redis: InMemoryTrackingRedis = tracking_env["redis"]
    settings: Settings = tracking_env["settings"]
    oid = tracking_env["order"].id

    with db_factory() as db:
        snapshot = build_tracking_snapshot(db, redis, order_id=oid, settings=settings)

    ev1 = publish_tracking_event(
        redis,
        order_id=oid,
        event_type="order_status_updated",
        payload={"order_status": "picked_up"},
        settings=settings,
    )
    ev2 = publish_tracking_event(
        redis,
        order_id=oid,
        event_type="order_status_updated",
        payload={"order_status": "in_transit"},
        settings=settings,
    )
    assert ev1 is not None and ev2 is not None

    from app.services import tracking_event_service as tes

    orig_replay = tes.replay_events_since
    race_fired = {"done": False}

    def _replay_with_concurrent_publish(*args, **kwargs):
        result = orig_replay(*args, **kwargs)
        if not race_fired["done"]:
            race_fired["done"] = True
            # Fires AFTER pubsub.subscribe() already ran, right as replay returns
            publish_tracking_event(
                redis,
                order_id=oid,
                event_type="order_delivered",
                payload={"order_status": "delivered"},
                settings=settings,
            )
        return result

    async def _run() -> list[str]:
        out: list[str] = []
        with patch("app.websocket.sse.replay_events_since", side_effect=_replay_with_concurrent_publish):
            async for chunk in stream_order_tracking_events(
                request=None,
                redis=redis,
                order_id=oid,
                initial_snapshot=snapshot,
                settings=settings,
                last_event_id=ev1["id"],
            ):
                out.append(chunk)
        return out

    frames = _parse_sse_frames("".join(asyncio.run(_run())))
    assert [f["event"] for f in frames] == ["order_status_updated", "order_delivered"]
    assert frames[0]["data"]["event_id"] == ev2["event_id"]


def test_duplicate_event_across_replay_and_pubsub_deduplicated(tracking_env: dict) -> None:
    """Audit 2: Overlapping replay and buffered Pub/Sub messages emit each stable event_id once."""
    db_factory = tracking_env["db_factory"]
    redis: InMemoryTrackingRedis = tracking_env["redis"]
    settings: Settings = tracking_env["settings"]
    oid = tracking_env["order"].id
    channel = tracking_channel_name(oid, settings)

    with db_factory() as db:
        snapshot = build_tracking_snapshot(db, redis, order_id=oid, settings=settings)

    ev1 = publish_tracking_event(
        redis,
        order_id=oid,
        event_type="order_status_updated",
        payload={"order_status": "picked_up"},
        settings=settings,
    )
    ev2 = publish_tracking_event(
        redis,
        order_id=oid,
        event_type="order_status_updated",
        payload={"order_status": "in_transit"},
        settings=settings,
    )
    assert ev1 is not None and ev2 is not None

    from app.services import tracking_event_service as tes

    orig_replay = tes.replay_events_since

    def _replay_plus_overlap_push(*args, **kwargs):
        result = orig_replay(*args, **kwargs)
        # Re-inject ev2 directly into active Pub/Sub buffer to simulate exact overlap
        redis.publish(channel, json.dumps(ev2))
        # Followed by terminal event
        publish_tracking_event(
            redis,
            order_id=oid,
            event_type="order_delivered",
            payload={"order_status": "delivered"},
            settings=settings,
        )
        return result

    async def _run() -> list[str]:
        out: list[str] = []
        with patch("app.websocket.sse.replay_events_since", side_effect=_replay_plus_overlap_push):
            async for chunk in stream_order_tracking_events(
                request=None,
                redis=redis,
                order_id=oid,
                initial_snapshot=snapshot,
                settings=settings,
                last_event_id=ev1["id"],
            ):
                out.append(chunk)
        return out

    frames = _parse_sse_frames("".join(asyncio.run(_run())))
    event_ids = [f["data"]["event_id"] for f in frames]
    assert [f["event"] for f in frames] == ["order_status_updated", "order_delivered"]
    assert len(event_ids) == len(set(event_ids))


def test_sse_mid_stream_redis_drop_replays_missed_event_on_recovery(tracking_env: dict) -> None:
    """Audit 3: Mid-stream Pub/Sub drop emits retry hint, resubscribes, and catches up missed stream events."""
    db_factory = tracking_env["db_factory"]
    redis: InMemoryTrackingRedis = tracking_env["redis"]
    settings: Settings = tracking_env["settings"]
    oid = tracking_env["order"].id

    with db_factory() as db:
        snapshot = build_tracking_snapshot(db, redis, order_id=oid, settings=settings)

    ev_seed = publish_tracking_event(
        redis,
        order_id=oid,
        event_type="order_status_updated",
        payload={"order_status": "picked_up"},
        settings=settings,
    )
    assert ev_seed is not None

    # Update snapshot cursor to ev_seed so reconnect replay starts after it
    snapshot = snapshot.model_copy(update={"last_event_id": ev_seed["id"]})

    dropped = {"done": False}
    orig_pubsub = redis.pubsub

    def _flaky_pubsub(*args, **kwargs):
        ps = orig_pubsub(*args, **kwargs)
        orig_get = ps.get_message

        def _drop_once(*ga, **gkw):
            if not dropped["done"]:
                dropped["done"] = True
                # Event written while Pub/Sub connection is broken
                publish_tracking_event(
                    redis,
                    order_id=oid,
                    event_type="order_delivered",
                    payload={"order_status": "delivered"},
                    settings=settings,
                )
                raise RedisConnectionError("Simulated mid-stream drop")
            return orig_get(*ga, **gkw)

        ps.get_message = _drop_once  # type: ignore[method-assign]
        return ps

    async def _run() -> list[str]:
        out: list[str] = []
        with patch.object(redis, "pubsub", side_effect=_flaky_pubsub):
            async for chunk in stream_order_tracking_events(
                request=None,
                redis=redis,
                order_id=oid,
                initial_snapshot=snapshot,
                settings=settings,
                heartbeat_seconds=10.0,
            ):
                out.append(chunk)
        return out

    raw = "".join(asyncio.run(_run()))
    assert "retry: 3000" in raw
    frames = _parse_sse_frames(raw)
    event_types = [f["event"] for f in frames if f["event"] != "message"]
    assert "tracking_snapshot" in event_types
    assert "order_delivered" in event_types


@pytest.mark.integration
def test_live_pg_memurai_tracking_pubsub_and_replay() -> None:
    """Live integration test against real PostgreSQL + Memurai (isolated keys, never flushes DB)."""
    base = get_settings()
    if not base.database_url.startswith("postgresql"):
        pytest.skip("DATABASE_URL is not PostgreSQL; skipping live Part 9 integration test.")

    engine = create_engine(base.database_url, pool_pre_ping=True, connect_args={"connect_timeout": 2})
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

    prefix = f"test:part9:{uuid.uuid4().hex[:8]}:"
    settings = base.model_copy(update={"tracking_channel_prefix": prefix, "eta_average_speed_kmh": 25.0})
    sf = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    created_ids: dict[str, uuid.UUID] = {}
    stream_key = None

    try:
        suffix = uuid.uuid4().hex[:10]
        with sf() as db:
            cust = User(
                full_name="Live Track Customer",
                email=f"p9-cust-{suffix}@example.com",
                phone_number=f"+917{suffix[:9]}",
                password_hash=hash_password("Pass1234!"),
                role=UserRole.CUSTOMER,
                account_status=AccountStatus.ACTIVE,
            )
            owner = User(
                full_name="Live Track Owner",
                email=f"p9-own-{suffix}@example.com",
                phone_number=f"+916{suffix[:9]}",
                password_hash=hash_password("Pass1234!"),
                role=UserRole.RESTAURANT,
                account_status=AccountStatus.ACTIVE,
            )
            rider_u = User(
                full_name="Live Track Rider",
                email=f"p9-rid-{suffix}@example.com",
                phone_number=f"+915{suffix[:9]}",
                password_hash=hash_password("Pass1234!"),
                role=UserRole.RIDER,
                account_status=AccountStatus.ACTIVE,
            )
            db.add_all([cust, owner, rider_u])
            db.flush()
            rp = RiderProfile(
                user_id=rider_u.id,
                vehicle_type=VehicleType.MOTORCYCLE,
                availability_status=RiderAvailability.BUSY,
                current_active_order_count=1,
            )
            rest = Restaurant(
                owner_user_id=owner.id,
                name=f"P9 Bistro {suffix}",
                address="Indiranagar",
                latitude=Decimal("12.971600"),
                longitude=Decimal("77.594600"),
                operating_status=RestaurantOperatingStatus.OPEN,
            )
            db.add_all([rp, rest])
            db.flush()
            order = Order(
                customer_user_id=cust.id,
                restaurant_id=rest.id,
                assigned_rider_id=rp.id,
                order_status=OrderStatus.ASSIGNED,
                delivery_address="Koramangala",
                delivery_latitude=Decimal("12.935200"),
                delivery_longitude=Decimal("77.624500"),
                subtotal=Decimal("200.00"),
                delivery_fee=Decimal("40.00"),
                total=Decimal("240.00"),
                idempotency_key=f"idem-p9-live-{uuid.uuid4().hex}",
            )
            db.add(order)
            db.commit()
            created_ids = {
                "cust": cust.id,
                "owner": owner.id,
                "rider_u": rider_u.id,
                "rp": rp.id,
                "rest": rest.id,
                "order": order.id,
            }
            stream_key = tracking_stream_key(order.id, settings)

            # Real GPS write -> real Redis GEO + Stream + Pub/Sub
            record_rider_location(
                db,
                redis,
                rider_profile=rp,
                target_user=rider_u,
                payload=RiderLocationUpdateRequest(lat=12.968, lng=77.598),
                settings=settings,
            )
            snapshot = build_tracking_snapshot(db, redis, order_id=order.id, settings=settings)

        assert snapshot.location_available is True
        assert snapshot.eta is not None
        assert snapshot.eta["destination_type"] == "restaurant"
        assert snapshot.eta["is_approximate"] is True

        async def _live_stream_test() -> list[str]:
            async def _consume() -> list[str]:
                out: list[str] = []
                async for chunk in stream_order_tracking_events(
                    request=None,
                    redis=redis,
                    order_id=created_ids["order"],
                    initial_snapshot=snapshot,
                    settings=settings,
                    heartbeat_seconds=5.0,
                ):
                    out.append(chunk)
                return out

            task = asyncio.create_task(_consume())
            await asyncio.sleep(0.15)
            publish_tracking_event(
                redis,
                order_id=created_ids["order"],
                event_type="order_status_updated",
                payload={"order_status": "picked_up", "external_status": "PICKED_UP"},
                settings=settings,
            )
            publish_tracking_event(
                redis,
                order_id=created_ids["order"],
                event_type="order_delivered",
                payload={"order_status": "delivered", "external_status": "DELIVERED"},
                settings=settings,
            )
            return await asyncio.wait_for(task, timeout=5.0)

        frames = _parse_sse_frames("".join(asyncio.run(_live_stream_test())))
        assert [f["event"] for f in frames] == ["tracking_snapshot", "order_status_updated", "order_delivered"]

        # Verify durable replay from real Memurai Redis Stream
        picked_up_id = frames[1]["id"]
        replayed = replay_events_since(
            redis,
            order_id=created_ids["order"],
            last_event_id=picked_up_id,
            settings=settings,
        )
        assert [e["event_type"] for e in replayed] == ["order_delivered"]
    finally:
        # Clean up isolated Redis keys only (never flush DB)
        try:
            for key in redis.keys(f"{prefix}*"):
                redis.delete(key)
            if "rp" in created_ids:
                redis.zrem(RIDER_GEO_KEY, str(created_ids["rp"]))
                redis.hdel(RIDER_LAST_SEEN_KEY, str(created_ids["rp"]))
                redis.delete(_meta_key(created_ids["rp"]))
        except Exception:
            pass
        redis.close()

        if created_ids:
            with sf() as db:
                if "order" in created_ids:
                    db.execute(delete(OrderStatusHistory).where(OrderStatusHistory.order_id == created_ids["order"]))
                    db.execute(delete(Payment).where(Payment.order_id == created_ids["order"]))
                    db.execute(delete(DispatchOffer).where(DispatchOffer.order_id == created_ids["order"]))
                    db.execute(delete(Order).where(Order.id == created_ids["order"]))
                if "rest" in created_ids:
                    db.execute(delete(Restaurant).where(Restaurant.id == created_ids["rest"]))
                if "rp" in created_ids:
                    db.execute(delete(RiderLocation).where(RiderLocation.rider_id == created_ids["rp"]))
                    db.execute(delete(RiderProfile).where(RiderProfile.id == created_ids["rp"]))
                for k in ("cust", "owner", "rider_u"):
                    if k in created_ids:
                        db.execute(delete(User).where(User.id == created_ids[k]))
                db.commit()
        engine.dispose()
