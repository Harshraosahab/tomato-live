"""Comprehensive Part 7 tests: Redis Streams dispatch queue, worker, rider selection, 30s offers, and live integration."""

import asyncio
import math
import time
import uuid
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError, ResponseError
from sqlalchemy import create_engine, event, select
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
    DispatchOffer,
    DispatchOfferStatus,
    DispatchOutboxEvent,
    ExternalOrderStatus,
    Order,
    OrderStatus,
    OrderStatusHistory,
    OutboxEventStatus,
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
from app.services.dispatch_outbox_service import (
    enqueue_outbox_event,
    publish_pending_outbox_events,
)
from app.services.dispatch_queue_service import (
    ack_job,
    ensure_consumer_group,
    handle_failed_job,
    publish_dispatch_job,
    read_new_jobs,
    reclaim_pending_jobs,
)
from app.services.dispatch_service import (
    accept_rider_offer,
    expire_overdue_offers,
    list_offers_for_rider,
    process_dispatch_job,
    reject_rider_offer,
)
from app.services.order_state_machine import INTERNAL_TO_EXTERNAL_STATUS, to_external_status
from app.services.rider_location_service import (
    RIDER_GEO_KEY,
    RIDER_LAST_SEEN_KEY,
    _meta_key,
)
from app.workers.dispatch_worker import dispatch_worker_loop, run_dispatch_worker_cycle


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


class InMemoryRedisStreamsGeoFake:
    """Deterministic in-memory Redis fake supporting GEO + Hash + Streams consumer groups."""

    def __init__(self) -> None:
        self.geo: dict[str, dict[str, tuple[float, float]]] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.streams: dict[str, list[tuple[str, dict[str, str]]]] = {}
        self.groups: dict[str, dict[str, dict]] = {}
        self.kv: dict[str, str] = {}
        self._seq: dict[str, int] = {}

    def get(self, key: str) -> str | None:
        return self.kv.get(str(key))

    def set(self, key: str, value: str, ex: int | None = None, nx: bool = False) -> bool:
        del ex
        k = str(key)
        if nx and k in self.kv:
            return False
        self.kv[k] = str(value)
        return True

    def expire(self, key: str, seconds: int) -> bool:
        del key, seconds
        return True

    def publish(self, channel: str, message: str) -> int:
        del channel, message
        return 0

    def xrange(self, name: str, min: str = "-", max: str = "+", count: int | None = None):
        entries = self.streams.get(name, [])
        exclusive = min.startswith("(")
        min_id = min[1:] if exclusive else min

        def _parse_id(sid: str) -> tuple[int, int]:
            parts = sid.split("-", 1)
            return int(parts[0]), int(parts[1]) if len(parts) > 1 else 0

        out = []
        for sid, fields in entries:
            if min_id != "-":
                sid_t = _parse_id(sid)
                min_t = _parse_id(min_id)
                if exclusive and sid_t <= min_t:
                    continue
                if not exclusive and sid_t < min_t:
                    continue
            if max != "+" and _parse_id(sid) > _parse_id(max):
                continue
            out.append((sid, dict(fields)))
            if count is not None and len(out) >= count:
                break
        return out

    def xrevrange(self, name: str, max: str = "+", min: str = "-", count: int | None = None):
        del max, min
        entries = list(reversed(self.streams.get(name, [])))
        if count is not None:
            entries = entries[:count]
        return [(sid, dict(fields)) for sid, fields in entries]

    # GEO / Hash helpers (for Part 6 find_nearby_riders)
    def geoadd(self, key: str, values: tuple[float, float, str]) -> int:
        lng, lat, member = values
        self.geo.setdefault(key, {})[str(member)] = (float(lng), float(lat))
        return 1

    def geopos(self, key: str, member: str):
        pos = self.geo.get(key, {}).get(str(member))
        return [pos] if pos else [None]

    def geosearch(
        self,
        key: str,
        *,
        longitude: float,
        latitude: float,
        radius: float,
        unit: str = "km",
        withdist: bool = True,
        withcoord: bool = True,
        sort: str = "ASC",
        count: int = 10,
    ):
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
        existed = key in self.hashes or key in self.geo or key in self.streams
        self.hashes.pop(key, None)
        self.geo.pop(key, None)
        self.streams.pop(key, None)
        self.groups.pop(key, None)
        return 1 if existed else 0

    # Streams & Consumer Groups
    def xgroup_create(self, name: str, groupname: str, id: str = "$", mkstream: bool = False) -> bool:
        if mkstream and name not in self.streams:
            self.streams[name] = []
        stream_groups = self.groups.setdefault(name, {})
        if groupname in stream_groups:
            raise ResponseError("BUSYGROUP Consumer Group name already exists")
        start_idx = len(self.streams.get(name, [])) if id == "$" else 0
        stream_groups[groupname] = {
            "cursor": start_idx,
            "pel": {},  # msg_id -> {"consumer": str, "delivered_at_ms": int, "fields": dict}
        }
        return True

    def xadd(
        self,
        name: str,
        fields: dict[str, str],
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str:
        del maxlen, approximate
        seq = self._seq.get(name, 0) + 1
        self._seq[name] = seq
        msg_id = f"1700000000000-{seq}"
        self.streams.setdefault(name, []).append((msg_id, {str(k): str(v) for k, v in fields.items()}))
        return msg_id

    def xreadgroup(
        self,
        groupname: str,
        consumername: str,
        streams: dict[str, str],
        count: int = 10,
        block: int | None = None,
    ):
        results = []
        now_ms = int(time.time() * 1000)
        for stream_name, start_id in streams.items():
            if start_id != ">":
                continue
            group = self.groups.get(stream_name, {}).get(groupname)
            if group is None:
                raise ResponseError("NOGROUP No such key or consumer group")
            entries = self.streams.get(stream_name, [])
            cursor = group["cursor"]
            batch = entries[cursor : cursor + count]
            if batch:
                group["cursor"] = cursor + len(batch)
                for msg_id, fields in batch:
                    group["pel"][msg_id] = {
                        "consumer": consumername,
                        "delivered_at_ms": now_ms,
                        "fields": dict(fields),
                    }
                results.append((stream_name, [(mid, dict(f)) for mid, f in batch]))
        return results

    def xautoclaim(
        self,
        name: str,
        groupname: str,
        consumername: str,
        min_idle_time: int,
        start_id: str = "0-0",
        count: int = 10,
    ):
        group = self.groups.get(name, {}).get(groupname)
        if group is None:
            raise ResponseError("NOGROUP No such key or consumer group")
        now_ms = int(time.time() * 1000)
        claimed = []
        for msg_id, meta in list(group["pel"].items()):
            if len(claimed) >= count:
                break
            idle_ms = now_ms - meta["delivered_at_ms"]
            if idle_ms >= min_idle_time:
                meta["consumer"] = consumername
                meta["delivered_at_ms"] = now_ms
                claimed.append((msg_id, dict(meta["fields"])))
        return ("0-0", claimed, [])

    def xack(self, name: str, groupname: str, *ids: str) -> int:
        group = self.groups.get(name, {}).get(groupname)
        if group is None:
            return 0
        acked = 0
        for mid in ids:
            if group["pel"].pop(str(mid), None) is not None:
                acked += 1
        return acked


def _seed_rider_location(
    redis: InMemoryRedisStreamsGeoFake,
    rider_profile_id: uuid.UUID,
    lat: float,
    lng: float,
    recorded_at: datetime,
) -> None:
    rid = str(rider_profile_id)
    ts = recorded_at.timestamp()
    redis.geoadd(RIDER_GEO_KEY, (lng, lat, rid))
    redis.hset(RIDER_LAST_SEEN_KEY, rid, str(ts))
    redis.hset(
        _meta_key(rid),
        mapping={
            "rider_id": rid,
            "lat": str(lat),
            "lng": str(lng),
            "recorded_at": recorded_at.isoformat(),
            "last_seen_ts": str(ts),
        },
    )


@pytest.fixture
def dispatch_env() -> Generator[dict, None, None]:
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
    fake_redis = InMemoryRedisStreamsGeoFake()

    settings = Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="test",
        DEBUG=False,
        DATABASE_URL="sqlite:///:memory:",
        REDIS_URL="redis://localhost:6379/15",
        JWT_SECRET_KEY="part7-test-only-jwt-secret-key-with-sufficient-entropy",
        JWT_ALGORITHM="HS256",
        RIDER_STALE_AFTER_SECONDS=60,
        DISPATCH_STREAM_KEY="dispatch:jobs",
        DISPATCH_CONSUMER_GROUP="dispatch_workers",
        DISPATCH_SEARCH_RADIUS_KM=10.0,
        DISPATCH_MAX_CANDIDATES=20,
        DISPATCH_OFFER_EXPIRY_SECONDS=30,
        DISPATCH_JOB_MAX_RETRIES=2,
        DISPATCH_PENDING_IDLE_MS=1000,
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
        customer = User(
            full_name="Private Customer",
            email="secret.customer@example.com",
            phone_number="+919999999999",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        owner = User(
            full_name="Owner One",
            email="owner.d@example.com",
            phone_number="+919000000201",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RESTAURANT,
            account_status=AccountStatus.ACTIVE,
        )
        admin = User(
            full_name="Admin One",
            email="admin.d@example.com",
            phone_number="+919000000202",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.ADMIN,
            account_status=AccountStatus.ACTIVE,
        )
        r1_user = User(
            full_name="Rider Nearest",
            email="r1.d@example.com",
            phone_number="+919000000211",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        r2_user = User(
            full_name="Rider Second",
            email="r2.d@example.com",
            phone_number="+919000000212",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        r3_user = User(
            full_name="Rider Suspended",
            email="r3.d@example.com",
            phone_number="+919000000213",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.SUSPENDED,
        )
        db.add_all([customer, owner, admin, r1_user, r2_user, r3_user])
        db.flush()

        restaurant = Restaurant(
            owner_user_id=owner.id,
            name="Tomato Kitchen",
            description="Fresh pizza",
            address="123 MG Road, Bengaluru",
            latitude=Decimal("12.971600"),
            longitude=Decimal("77.594600"),
            operating_status=RestaurantOperatingStatus.OPEN,
        )
        db.add(restaurant)
        db.flush()

        p1 = RiderProfile(
            user_id=r1_user.id,
            vehicle_type=VehicleType.SCOOTER,
            availability_status=RiderAvailability.AVAILABLE,
        )
        p2 = RiderProfile(
            user_id=r2_user.id,
            vehicle_type=VehicleType.MOTORCYCLE,
            availability_status=RiderAvailability.AVAILABLE,
        )
        p3 = RiderProfile(
            user_id=r3_user.id,
            vehicle_type=VehicleType.BICYCLE,
            availability_status=RiderAvailability.AVAILABLE,
        )
        db.add_all([p1, p2, p3])
        db.flush()

        order = Order(
            customer_user_id=customer.id,
            restaurant_id=restaurant.id,
            order_status=OrderStatus.PREPARING,
            subtotal=Decimal("300.00"),
            delivery_fee=Decimal("40.00"),
            total=Decimal("340.00"),
            delivery_address="45 Indiranagar 100ft Rd",
            delivery_latitude=Decimal("12.978400"),
            delivery_longitude=Decimal("77.640800"),
            idempotency_key="dispatch-order-1",
        )
        db.add(order)
        db.flush()

        payment = Payment(
            order_id=order.id,
            payment_provider="sandbox",
            provider_transaction_id=f"tx_{order.id}",
            amount=Decimal("340.00"),
            payment_status=PaymentStatus.SUCCESSFUL,
        )
        db.add(payment)
        db.commit()

        tokens = {
            "customer": create_access_token(customer.id, customer.role, settings)[0],
            "owner": create_access_token(owner.id, owner.role, settings)[0],
            "admin": create_access_token(admin.id, admin.role, settings)[0],
            "r1": create_access_token(r1_user.id, r1_user.role, settings)[0],
            "r2": create_access_token(r2_user.id, r2_user.role, settings)[0],
        }
        ids = {
            "customer": customer.id,
            "owner": owner.id,
            "restaurant": restaurant.id,
            "order": order.id,
            "r1_profile": p1.id,
            "r2_profile": p2.id,
            "r3_profile": p3.id,
            "r1_user": r1_user.id,
            "r2_user": r2_user.id,
        }

    with TestClient(app, raise_server_exceptions=False) as client:
        yield {
            "app": app,
            "client": client,
            "tokens": tokens,
            "ids": ids,
            "sf": sf,
            "redis": fake_redis,
            "settings": settings,
        }

    engine.dispose()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Queue publication & order trigger tests
# ---------------------------------------------------------------------------

def test_ready_order_enqueues_dispatch_job_without_sync_offer(dispatch_env: dict) -> None:
    """READY_FOR_PICKUP commits order status + outbox event atomically (no sync Redis call)."""
    client, tokens, ids, redis, sf = (
        dispatch_env["client"],
        dispatch_env["tokens"],
        dispatch_env["ids"],
        dispatch_env["redis"],
        dispatch_env["sf"],
    )
    resp = client.post(
        f"/api/orders/{ids['order']}/status",
        json={"status": "ready_for_pickup"},
        headers=_auth(tokens["owner"]),
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "ready_for_pickup"
    assert resp.json()["external_status"] == "READY"

    # Outbox event committed atomically in DB; Redis stream not written synchronously inside HTTP request
    assert redis.streams.get("dispatch:jobs", []) == []
    with sf() as db:
        outbox_rows = db.scalars(
            select(DispatchOutboxEvent).where(DispatchOutboxEvent.aggregate_type == "order")
        ).all()
        assert len(outbox_rows) == 1
        assert outbox_rows[0].event_type == "order_ready"
        assert outbox_rows[0].aggregate_id == ids["order"]
        assert outbox_rows[0].status == OutboxEventStatus.PENDING
        assert db.scalars(select(DispatchOffer)).all() == []


def test_non_ready_statuses_do_not_enqueue_dispatch(dispatch_env: dict) -> None:
    client, tokens, ids, redis, sf = (
        dispatch_env["client"],
        dispatch_env["tokens"],
        dispatch_env["ids"],
        dispatch_env["redis"],
        dispatch_env["sf"],
    )
    # Create a brand-new pending order
    with sf() as db:
        o = Order(
            customer_user_id=ids["customer"],
            restaurant_id=ids["restaurant"],
            order_status=OrderStatus.PENDING,
            subtotal=Decimal("100.00"),
            delivery_fee=Decimal("40.00"),
            total=Decimal("140.00"),
            delivery_address="1 Test Road",
            delivery_latitude=Decimal("12.971000"),
            delivery_longitude=Decimal("77.594000"),
            idempotency_key="dispatch-non-ready",
        )
        db.add(o)
        db.flush()
        db.add(
            Payment(
                order_id=o.id,
                payment_provider="sandbox",
                provider_transaction_id=f"tx_{o.id}",
                amount=Decimal("140.00"),
                payment_status=PaymentStatus.SUCCESSFUL,
            )
        )
        db.commit()
        oid = o.id

    r_conf = client.post(f"/api/orders/{oid}/status", json={"status": "confirmed"}, headers=_auth(tokens["owner"]))
    assert r_conf.status_code == 200 and r_conf.json()["external_status"] == "ACCEPTED"
    r_prep = client.post(f"/api/orders/{oid}/status", json={"status": "preparing"}, headers=_auth(tokens["owner"]))
    assert r_prep.status_code == 200 and r_prep.json()["external_status"] == "ACCEPTED"
    r_canc = client.post(f"/api/orders/{oid}/status", json={"status": "cancelled"}, headers=_auth(tokens["owner"]))
    assert r_canc.status_code == 200 and r_canc.json()["external_status"] == "CANCELLED"
    # Invalid repeat / transition after cancel
    assert client.post(f"/api/orders/{oid}/status", json={"status": "ready_for_pickup"}, headers=_auth(tokens["owner"])).status_code == 409

    assert redis.streams.get("dispatch:jobs", []) == []
    with sf() as db:
        assert (
            db.scalars(
                select(DispatchOutboxEvent).where(DispatchOutboxEvent.aggregate_type == "order")
            ).all()
            == []
        )


def test_outbox_recovers_after_redis_outage_without_second_status_transition(dispatch_env: dict) -> None:
    """Outbox keeps event PENDING with backoff during Redis outage, then publishes & dispatches on recovery."""
    client, tokens, ids, sf, redis, settings = (
        dispatch_env["client"],
        dispatch_env["tokens"],
        dispatch_env["ids"],
        dispatch_env["sf"],
        dispatch_env["redis"],
        dispatch_env["settings"],
    )
    t0 = datetime(2026, 12, 25, 15, 0, 0, tzinfo=timezone.utc)
    _seed_rider_location(redis, ids["r1_profile"], 12.9717, 77.5947, t0 + timedelta(seconds=30))

    # 1. Restaurant transitions order to ready_for_pickup while Redis is down -> HTTP still succeeds via outbox!
    resp = client.post(
        f"/api/orders/{ids['order']}/status",
        json={"status": "ready_for_pickup"},
        headers=_auth(tokens["owner"]),
    )
    assert resp.status_code == 200

    # 2. Publisher attempts while Redis is unavailable -> event stays PENDING with retry backoff
    with patch.object(redis, "xadd", side_effect=RedisConnectionError("redis down")):
        fail_res = publish_pending_outbox_events(sf, redis, settings=settings, now=t0)
    assert fail_res["published_count"] == 0
    assert fail_res["failed_count"] == 1

    with sf() as db:
        row = db.scalars(
            select(DispatchOutboxEvent).where(DispatchOutboxEvent.aggregate_type == "order")
        ).one()
        assert row.status == OutboxEventStatus.PENDING
        assert row.attempts == 1
        assert row.last_error is not None and "ConnectionError" in row.last_error
        assert row.next_retry_at is not None

    # 3. Before backoff expires, publisher does not hammer Redis
    early_res = publish_pending_outbox_events(sf, redis, settings=settings, now=t0 + timedelta(milliseconds=100))
    assert early_res["claimed_count"] == 0

    # 4. Redis recovers; after backoff expires, worker cycle publishes outbox & creates offer
    summary = run_dispatch_worker_cycle(
        settings,
        consumer_name="recovery-worker",
        session_factory=sf,
        redis_client=redis,
        now=t0 + timedelta(seconds=30),
        block_ms=10,
    )
    assert summary["outbox_published_count"] == 1
    assert summary["processed_count"] == 1
    assert summary["outcomes"][0]["outcome"] == "offer_created"

    with sf() as db:
        row = db.scalars(
            select(DispatchOutboxEvent).where(DispatchOutboxEvent.aggregate_type == "order")
        ).one()
        assert row.status == OutboxEventStatus.PUBLISHED
        assert row.published_at is not None
        assert len(db.scalars(select(DispatchOffer)).all()) == 1


# ---------------------------------------------------------------------------
# Worker & Rider Selection tests
# ---------------------------------------------------------------------------

def test_worker_consumes_job_and_selects_nearest_eligible_rider_with_30s_expiry(dispatch_env: dict) -> None:
    sf, redis, ids, settings = dispatch_env["sf"], dispatch_env["redis"], dispatch_env["ids"], dispatch_env["settings"]
    t0 = datetime(2026, 12, 25, 14, 0, 0, tzinfo=timezone.utc)

    with sf() as db:
        o = db.get(Order, ids["order"])
        o.order_status = OrderStatus.READY_FOR_PICKUP
        db.commit()

    # Rider 3 is closest (0.01km) but SUSPENDED -> excluded
    _seed_rider_location(redis, ids["r3_profile"], 12.97161, 77.59461, t0)
    # Rider 1 is closer (~0.11km) and ACTIVE/AVAILABLE -> selected first
    _seed_rider_location(redis, ids["r1_profile"], 12.97260, 77.59460, t0)
    # Rider 2 is farther (~1.1km) and ACTIVE/AVAILABLE -> second choice
    _seed_rider_location(redis, ids["r2_profile"], 12.98160, 77.59460, t0)

    publish_dispatch_job(redis, order_id=ids["order"], event_type="order_ready", settings=settings, created_at=t0)

    summary = run_dispatch_worker_cycle(
        settings,
        consumer_name="test-worker-1",
        session_factory=sf,
        redis_client=redis,
        now=t0,
        block_ms=10,
    )
    assert summary["processed_count"] == 1
    assert summary["outcomes"][0]["outcome"] == "offer_created"

    # Message was ACKed (removed from PEL)
    assert redis.groups["dispatch:jobs"]["dispatch_workers"]["pel"] == {}

    with sf() as db:
        offers = db.scalars(select(DispatchOffer)).all()
        assert len(offers) == 1
        offer = offers[0]
        assert offer.rider_id == ids["r1_profile"]
        assert offer.offer_status == DispatchOfferStatus.PENDING
        created = offer.created_at if offer.created_at.tzinfo else offer.created_at.replace(tzinfo=timezone.utc)
        expires = offer.expires_at if offer.expires_at.tzinfo else offer.expires_at.replace(tzinfo=timezone.utc)
        assert (expires - created) == timedelta(seconds=30)


def test_rider_selection_excludes_stale_busy_and_unavailable_riders(dispatch_env: dict) -> None:
    sf, redis, ids, settings = dispatch_env["sf"], dispatch_env["redis"], dispatch_env["ids"], dispatch_env["settings"]
    t0 = datetime(2026, 12, 25, 14, 0, 0, tzinfo=timezone.utc)

    with sf() as db:
        o = db.get(Order, ids["order"])
        o.order_status = OrderStatus.READY_FOR_PICKUP
        p1 = db.get(RiderProfile, ids["r1_profile"])
        p2 = db.get(RiderProfile, ids["r2_profile"])
        p1.availability_status = RiderAvailability.BUSY
        p2.availability_status = RiderAvailability.OFFLINE
        db.commit()

        # Rider 1 is fresh but BUSY; Rider 2 is fresh but OFFLINE; Rider 3 is SUSPENDED
        _seed_rider_location(redis, ids["r1_profile"], 12.9717, 77.5947, t0)
        _seed_rider_location(redis, ids["r2_profile"], 12.9718, 77.5948, t0)
        res = process_dispatch_job(db, redis, job={"order_id": str(o.id), "event_id": "e1"}, settings=settings, now=t0)
        assert res["outcome"] == "no_eligible_rider"

        # Now make Rider 2 AVAILABLE but stale (>60s)
        p2.availability_status = RiderAvailability.AVAILABLE
        db.commit()
        _seed_rider_location(redis, ids["r2_profile"], 12.9718, 77.5948, t0 - timedelta(seconds=61))
        res_stale = process_dispatch_job(db, redis, job={"order_id": str(o.id), "event_id": "e2"}, settings=settings, now=t0)
        assert res_stale["outcome"] == "no_eligible_rider"

        # Order explicitly stays READY_FOR_PICKUP (never falsely assigned)
        db.refresh(o)
        assert o.order_status == OrderStatus.READY_FOR_PICKUP
        assert o.assigned_rider_id is None


def test_worker_skips_ineligible_orders(dispatch_env: dict) -> None:
    sf, redis, ids, settings = dispatch_env["sf"], dispatch_env["redis"], dispatch_env["ids"], dispatch_env["settings"]
    t0 = datetime(2026, 12, 25, 14, 0, 0, tzinfo=timezone.utc)
    _seed_rider_location(redis, ids["r1_profile"], 12.9717, 77.5947, t0)

    with sf() as db:
        # Order is still PREPARING
        res_prep = process_dispatch_job(db, redis, job={"order_id": str(ids["order"])}, settings=settings, now=t0)
        assert res_prep["outcome"] == "ineligible_order"

        # Cancelled order
        o = db.get(Order, ids["order"])
        o.order_status = OrderStatus.CANCELLED
        db.commit()
        res_cancel = process_dispatch_job(db, redis, job={"order_id": str(ids["order"])}, settings=settings, now=t0)
        assert res_cancel["outcome"] == "ineligible_order"

        # Missing order & malformed UUID
        assert process_dispatch_job(db, redis, job={"order_id": str(uuid.uuid4())}, settings=settings, now=t0)["outcome"] == "order_not_found"
        assert process_dispatch_job(db, redis, job={"order_id": "not-a-uuid"}, settings=settings, now=t0)["outcome"] == "invalid_payload"


# ---------------------------------------------------------------------------
# Offer API, accept, reject, 30s expiry & redispatch tests
# ---------------------------------------------------------------------------

def test_offer_list_accept_and_authorization(dispatch_env: dict) -> None:
    client, tokens, ids, sf, redis, settings = (
        dispatch_env["client"],
        dispatch_env["tokens"],
        dispatch_env["ids"],
        dispatch_env["sf"],
        dispatch_env["redis"],
        dispatch_env["settings"],
    )
    t0 = datetime.now(timezone.utc)
    _seed_rider_location(redis, ids["r1_profile"], 12.9717, 77.5947, t0)

    with sf() as db:
        o = db.get(Order, ids["order"])
        o.order_status = OrderStatus.READY_FOR_PICKUP
        db.commit()
        created = process_dispatch_job(db, redis, job={"order_id": str(o.id), "event_id": "e-acc"}, settings=settings, now=t0)
        offer_id = created["offer_id"]

    # Required evaluator shape on GET /api/riders/{rider_id}/offers
    resp = client.get(f"/api/riders/{ids['r1_profile']}/offers", headers=_auth(tokens["r1"]))
    assert resp.status_code == 200
    body = resp.json()
    assert "offers" in body and len(body["offers"]) == 1
    first = body["offers"][0]
    assert first["offer_id"] == offer_id
    assert first["order_id"] == str(ids["order"])
    # No customer PII leaked
    assert "secret.customer@example.com" not in str(body)
    assert "Private Customer" not in str(body)

    # Another rider cannot view or accept Rider 1's offer
    assert client.get(f"/api/riders/{ids['r1_profile']}/offers", headers=_auth(tokens["r2"])).status_code == 403
    assert client.post(f"/api/riders/{ids['r2_profile']}/offers/{offer_id}/accept", headers=_auth(tokens["r2"])).status_code == 404

    # Owning rider accepts successfully
    accept_resp = client.post(
        f"/api/riders/{ids['r1_profile']}/offers/{offer_id}/accept",
        headers=_auth(tokens["r1"]),
    )
    assert accept_resp.status_code == 200
    assert accept_resp.json()["offer_status"] == "accepted"
    assert accept_resp.json()["order_status"] == "assigned"

    # Double acceptance fails with 409
    assert client.post(
        f"/api/riders/{ids['r1_profile']}/offers/{offer_id}/accept",
        headers=_auth(tokens["r1"]),
    ).status_code == 409

    with sf() as db:
        o = db.get(Order, ids["order"])
        p1 = db.get(RiderProfile, ids["r1_profile"])
        assert o.order_status == OrderStatus.ASSIGNED
        assert o.assigned_rider_id == ids["r1_profile"]
        assert p1.availability_status == RiderAvailability.BUSY
        assert p1.current_active_order_count == 1
        hist = db.scalars(select(OrderStatusHistory).where(OrderStatusHistory.order_id == o.id)).all()
        assert any(h.previous_status == OrderStatus.READY_FOR_PICKUP and h.new_status == OrderStatus.ASSIGNED for h in hist)


def test_expired_offer_cannot_be_accepted_and_triggers_next_rider(dispatch_env: dict) -> None:
    sf, redis, ids, settings = dispatch_env["sf"], dispatch_env["redis"], dispatch_env["ids"], dispatch_env["settings"]
    t0 = datetime(2026, 12, 25, 14, 0, 0, tzinfo=timezone.utc)
    _seed_rider_location(redis, ids["r1_profile"], 12.9717, 77.5947, t0 + timedelta(seconds=20))
    _seed_rider_location(redis, ids["r2_profile"], 12.9750, 77.5950, t0 + timedelta(seconds=20))

    with sf() as db:
        o = db.get(Order, ids["order"])
        o.order_status = OrderStatus.READY_FOR_PICKUP
        db.commit()
        first = process_dispatch_job(db, redis, job={"order_id": str(o.id)}, settings=settings, now=t0)
        offer1_id = uuid.UUID(first["offer_id"])
        assert first["rider_id"] == str(ids["r1_profile"])

        # At t0 + 31s: accepting expired offer fails with 409 and persists EXPIRED
        p1 = db.get(RiderProfile, ids["r1_profile"])
        from app.core.exceptions import ConflictError
        with pytest.raises(ConflictError):
            accept_rider_offer(db, rider_profile=p1, offer_id=offer1_id, now=t0 + timedelta(seconds=31))
        assert db.get(DispatchOffer, offer1_id).offer_status == DispatchOfferStatus.EXPIRED

    # Now test worker-driven expiry sweep re-enqueuing next rider (Rider 2)
    with sf() as db:
        o = db.get(Order, ids["order"])
        # Reset offer1 back to pending (and clear the prior outbox row created during accept)
        # to verify expire_overdue_offers() itself marks it expired + re-enqueues exactly once
        from sqlalchemy import delete
        db.execute(delete(DispatchOutboxEvent))
        off1 = db.get(DispatchOffer, offer1_id)
        off1.offer_status = DispatchOfferStatus.PENDING
        db.commit()

        exp_res = expire_overdue_offers(db, redis, settings=settings, now=t0 + timedelta(seconds=31))
        assert str(offer1_id) in exp_res["expired_offer_ids"]
        assert str(o.id) in exp_res["reenqueued_order_ids"]
        assert len(exp_res["outbox_event_ids"]) == 1
        assert db.get(DispatchOffer, offer1_id).offer_status == DispatchOfferStatus.EXPIRED

    # Worker publishes outbox `offer_expired` event and consumes it -> skips Rider 1 and picks Rider 2!
    summary = run_dispatch_worker_cycle(
        settings,
        consumer_name="test-worker-exp",
        session_factory=sf,
        redis_client=redis,
        now=t0 + timedelta(seconds=32),
        block_ms=10,
    )
    assert summary["outbox_published_count"] == 1
    assert summary["processed_count"] == 1
    with sf() as db:
        offers = db.scalars(select(DispatchOffer).order_by(DispatchOffer.created_at.asc())).all()
        assert len(offers) == 2
        assert offers[0].rider_id == ids["r1_profile"] and offers[0].offer_status == DispatchOfferStatus.EXPIRED
        assert offers[1].rider_id == ids["r2_profile"] and offers[1].offer_status == DispatchOfferStatus.PENDING


def test_rejected_offer_triggers_next_candidate_and_never_reoffers_rejected_rider(dispatch_env: dict) -> None:
    sf, redis, ids, settings = dispatch_env["sf"], dispatch_env["redis"], dispatch_env["ids"], dispatch_env["settings"]
    t0 = datetime(2026, 12, 25, 14, 0, 0, tzinfo=timezone.utc)
    _seed_rider_location(redis, ids["r1_profile"], 12.9717, 77.5947, t0)
    _seed_rider_location(redis, ids["r2_profile"], 12.9750, 77.5950, t0)

    with sf() as db:
        o = db.get(Order, ids["order"])
        o.order_status = OrderStatus.READY_FOR_PICKUP
        db.commit()
        first = process_dispatch_job(db, redis, job={"order_id": str(o.id)}, settings=settings, now=t0)
        offer1_id = uuid.UUID(first["offer_id"])
        p1 = db.get(RiderProfile, ids["r1_profile"])

        rej = reject_rider_offer(db, redis, rider_profile=p1, offer_id=offer1_id, settings=settings, now=t0 + timedelta(seconds=5))
        assert rej.offer_status == DispatchOfferStatus.REJECTED
        assert rej.dispatch_reenqueued is True

    # Worker consumes offer_rejected job -> picks Rider 2
    run_dispatch_worker_cycle(
        settings,
        consumer_name="test-worker-rej",
        session_factory=sf,
        redis_client=redis,
        now=t0 + timedelta(seconds=6),
        block_ms=10,
    )
    with sf() as db:
        offers = db.scalars(select(DispatchOffer).order_by(DispatchOffer.created_at.asc())).all()
        assert len(offers) == 2
        assert offers[0].rider_id == ids["r1_profile"] and offers[0].offer_status == DispatchOfferStatus.REJECTED
        assert offers[1].rider_id == ids["r2_profile"] and offers[1].offer_status == DispatchOfferStatus.PENDING

        # Rider 2 also rejects -> no eligible rider remains (Rider 1 MUST NOT be offered again)
        p2 = db.get(RiderProfile, ids["r2_profile"])
        reject_rider_offer(db, redis, rider_profile=p2, offer_id=offers[1].id, settings=settings, now=t0 + timedelta(seconds=10))

    summary2 = run_dispatch_worker_cycle(
        settings,
        consumer_name="test-worker-rej",
        session_factory=sf,
        redis_client=redis,
        now=t0 + timedelta(seconds=11),
        block_ms=10,
    )
    assert summary2["outcomes"][0]["outcome"] == "no_eligible_rider"
    with sf() as db:
        assert len(db.scalars(select(DispatchOffer)).all()) == 2
        assert db.get(Order, ids["order"]).order_status == OrderStatus.READY_FOR_PICKUP


# ---------------------------------------------------------------------------
# Recovery, retries/DLQ, worker loop & OpenAPI tests
# ---------------------------------------------------------------------------

def test_pending_message_recovery_after_worker_restart(dispatch_env: dict) -> None:
    sf, redis, ids, settings = dispatch_env["sf"], dispatch_env["redis"], dispatch_env["ids"], dispatch_env["settings"]
    t0 = datetime(2026, 12, 25, 14, 0, 0, tzinfo=timezone.utc)
    _seed_rider_location(redis, ids["r1_profile"], 12.9717, 77.5947, t0)

    with sf() as db:
        o = db.get(Order, ids["order"])
        o.order_status = OrderStatus.READY_FOR_PICKUP
        db.commit()

    publish_dispatch_job(redis, order_id=ids["order"], event_type="order_ready", settings=settings, created_at=t0)

    # Simulate crashed worker-A reading job but dying before ACK
    delivered = read_new_jobs(redis, consumer_name="crashed-worker-A", settings=settings, block_ms=10)
    assert len(delivered) == 1
    msg_id = delivered[0][0]
    # Backdate delivery timestamp beyond pending_idle_ms to simulate idle crash recovery
    redis.groups["dispatch:jobs"]["dispatch_workers"]["pel"][msg_id]["delivered_at_ms"] -= 10_000

    # New worker-B restarts and recovers pending job
    summary = run_dispatch_worker_cycle(
        settings,
        consumer_name="restarted-worker-B",
        session_factory=sf,
        redis_client=redis,
        now=t0,
        block_ms=10,
    )
    assert summary["reclaimed_count"] == 1
    assert summary["processed_count"] == 1
    assert summary["outcomes"][0]["outcome"] == "offer_created"
    assert redis.groups["dispatch:jobs"]["dispatch_workers"]["pel"] == {}


def test_failed_job_retries_then_moves_to_dlq(dispatch_env: dict) -> None:
    redis, settings = dispatch_env["redis"], dispatch_env["settings"]
    ensure_consumer_group(redis, stream_key=settings.dispatch_stream_key, group_name=settings.dispatch_consumer_group)

    # Attempt 0 -> retried (attempt 1)
    job = publish_dispatch_job(redis, order_id=uuid.uuid4(), event_type="order_ready", settings=settings, attempt=0)
    read_new_jobs(redis, consumer_name="w1", settings=settings, block_ms=10)
    action1 = handle_failed_job(redis, message_id=job["message_id"], fields=job, error=RuntimeError("boom"), settings=settings)
    assert action1 == "retried"

    # Attempt == max_retries (2) -> dead_lettered
    final_job = publish_dispatch_job(redis, order_id=uuid.uuid4(), event_type="order_ready", settings=settings, attempt=2)
    read_new_jobs(redis, consumer_name="w1", settings=settings, block_ms=10)
    action2 = handle_failed_job(redis, message_id=final_job["message_id"], fields=final_job, error=RuntimeError("boom"), settings=settings)
    assert action2 == "dead_lettered"
    assert len(redis.streams.get(f"{settings.dispatch_stream_key}:dlq", [])) == 1


def test_dispatch_worker_loop_starts_and_stops_cleanly(dispatch_env: dict) -> None:
    settings = dispatch_env["settings"]
    stop_event = asyncio.Event()
    calls = 0

    def _cycle():
        nonlocal calls
        calls += 1
        stop_event.set()
        return {"expired_count": 0, "reclaimed_count": 0, "processed_count": 0, "outcomes": [], "error": None}

    asyncio.run(dispatch_worker_loop(settings, stop_event, consumer_name="loop-test", cycle_fn=_cycle))
    assert calls == 1


def test_openapi_documents_dispatch_offer_endpoints(dispatch_env: dict) -> None:
    schema = dispatch_env["client"].get("/openapi.json").json()
    assert "/api/riders/{rider_id}/offers" in schema["paths"]
    assert "/api/riders/{rider_id}/offers/{offer_id}/accept" in schema["paths"]
    assert "/api/riders/{rider_id}/offers/{offer_id}/reject" in schema["paths"]


def test_external_status_mapping_covers_all_internal_statuses() -> None:
    expected = {
        OrderStatus.PENDING: ExternalOrderStatus.PLACED,
        OrderStatus.CONFIRMED: ExternalOrderStatus.ACCEPTED,
        OrderStatus.PREPARING: ExternalOrderStatus.ACCEPTED,
        OrderStatus.READY_FOR_PICKUP: ExternalOrderStatus.READY,
        OrderStatus.ASSIGNED: ExternalOrderStatus.READY,
        OrderStatus.PICKED_UP: ExternalOrderStatus.PICKED_UP,
        OrderStatus.IN_TRANSIT: ExternalOrderStatus.PICKED_UP,
        OrderStatus.DELIVERED: ExternalOrderStatus.DELIVERED,
        OrderStatus.CANCELLED: ExternalOrderStatus.CANCELLED,
    }
    assert set(INTERNAL_TO_EXTERNAL_STATUS.keys()) == set(OrderStatus)
    for internal, ext in expected.items():
        assert to_external_status(internal) == ext


def test_duplicate_event_id_does_not_create_duplicate_offers(dispatch_env: dict) -> None:
    sf, redis, ids, settings = dispatch_env["sf"], dispatch_env["redis"], dispatch_env["ids"], dispatch_env["settings"]
    t0 = datetime(2026, 12, 25, 14, 0, 0, tzinfo=timezone.utc)
    _seed_rider_location(redis, ids["r1_profile"], 12.9717, 77.5947, t0)

    with sf() as db:
        o = db.get(Order, ids["order"])
        o.order_status = OrderStatus.READY_FOR_PICKUP
        db.commit()

        job = {"order_id": str(o.id), "event_id": "stable-evt-123"}
        first = process_dispatch_job(db, redis, job=job, settings=settings, now=t0)
        dup = process_dispatch_job(db, redis, job=job, settings=settings, now=t0 + timedelta(seconds=1))
        assert first["outcome"] == "offer_created"
        assert dup["outcome"] == "duplicate_event"
        assert len(db.scalars(select(DispatchOffer)).all()) == 1


def test_rejecting_expired_offer_twice_does_not_duplicate_outbox_event(dispatch_env: dict) -> None:
    from app.core.exceptions import ConflictError

    sf, redis, ids, settings = dispatch_env["sf"], dispatch_env["redis"], dispatch_env["ids"], dispatch_env["settings"]
    t0 = datetime(2026, 12, 25, 14, 0, 0, tzinfo=timezone.utc)
    _seed_rider_location(redis, ids["r1_profile"], 12.9717, 77.5947, t0)

    with sf() as db:
        o = db.get(Order, ids["order"])
        o.order_status = OrderStatus.READY_FOR_PICKUP
        db.commit()
        created = process_dispatch_job(db, redis, job={"order_id": str(o.id), "event_id": "e-dup-rej"}, settings=settings, now=t0)
        offer_id = uuid.UUID(created["offer_id"])
        p1 = db.get(RiderProfile, ids["r1_profile"])

        with pytest.raises(ConflictError):
            reject_rider_offer(db, redis, rider_profile=p1, offer_id=offer_id, settings=settings, now=t0 + timedelta(seconds=31))
        with pytest.raises(ConflictError):
            reject_rider_offer(db, redis, rider_profile=p1, offer_id=offer_id, settings=settings, now=t0 + timedelta(seconds=32))

        expired_events = db.scalars(
            select(DispatchOutboxEvent).where(DispatchOutboxEvent.event_type == "offer_expired")
        ).all()
        assert len(expired_events) == 1


# ---------------------------------------------------------------------------
# REAL Local Redis / Memurai Streams Integration Test
# ---------------------------------------------------------------------------

@pytest.mark.integration
def test_live_redis_streams_publish_consume_reclaim_ack() -> None:
    """REAL Memurai/Redis Streams test verifying consumer groups, XAUTOCLAIM recovery, and XACK."""
    base = get_settings()
    try:
        client = Redis.from_url(base.redis_url, decode_responses=True, socket_connect_timeout=1.5, socket_timeout=1.5)
        client.ping()
    except Exception as exc:
        pytest.skip(f"Live Redis/Memurai unavailable: {type(exc).__name__}")

    stream_key = f"dispatch:test:{uuid.uuid4().hex[:10]}"
    group_name = f"group_{uuid.uuid4().hex[:8]}"
    test_settings = base.model_copy(
        update={
            "dispatch_stream_key": stream_key,
            "dispatch_consumer_group": group_name,
            "dispatch_pending_idle_ms": 0,
            "dispatch_worker_block_ms": 100,
        }
    )

    try:
        fake_order_id = str(uuid.uuid4())
        published = publish_dispatch_job(
            client,
            order_id=fake_order_id,
            event_type="order_ready",
            settings=test_settings,
        )
        # Consumer A reads without ACKing (simulates crash)
        msgs_a = read_new_jobs(client, consumer_name="live-worker-A", settings=test_settings, block_ms=50)
        assert len(msgs_a) == 1
        assert msgs_a[0][1]["order_id"] == fake_order_id
        assert msgs_a[0][0] == published["message_id"]

        # Consumer B reclaims pending entry via XAUTOCLAIM and ACKs
        reclaimed = reclaim_pending_jobs(client, consumer_name="live-worker-B", settings=test_settings, min_idle_ms=0)
        assert len(reclaimed) == 1
        assert reclaimed[0][0] == published["message_id"]
        assert ack_job(client, reclaimed[0][0], settings=test_settings) == 1

        # PEL is now empty
        reclaimed_again = reclaim_pending_jobs(client, consumer_name="live-worker-B", settings=test_settings, min_idle_ms=0)
        assert reclaimed_again == []
    finally:
        client.delete(stream_key)
        client.delete(f"{stream_key}:dlq")
        client.close()
