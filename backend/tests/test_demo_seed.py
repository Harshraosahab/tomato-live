"""Tests for idempotent evaluator demo seeding, RBAC, and full delivery workflow."""

from __future__ import annotations

import json
import math
import time
import uuid
from collections.abc import Generator
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config.settings import Settings
from app.core.security import hash_password, verify_password
from app.database.redis import get_redis
from app.database.session import get_db
from app.main import create_app
from app.models import Base
from app.models.dispatch import DispatchOffer, DispatchOutboxEvent
from app.models.enums import (
    AccountStatus,
    OrderStatus,
    OutboxEventStatus,
    UserRole,
)
from app.models.order import Order, OrderItem, OrderStatusHistory
from app.models.payment import Payment
from app.models.restaurant import MenuItem, Restaurant
from app.models.rider import RiderProfile
from app.models.support import SupportConversation, SupportMessage
from app.models.user import User
from app.services.dispatch_service import process_dispatch_job
from app.services.payment_service import sign_webhook_payload
from app.services.rider_location_service import RIDER_GEO_KEY, RIDER_LAST_SEEN_KEY, _meta_key
from scripts.seed_demo import DEMO_USERS, reset_demo_orders, seed_demo


class _FakePipe:
    def __init__(self, store: _FakeGeoRedis) -> None:
        self._store = store
        self._ops: list = []

    def geoadd(self, key: str, values: tuple[float, float, str]) -> _FakePipe:
        self._ops.append(("geoadd", key, values))
        return self

    def hset(self, key: str, field: str | None = None, value: str | None = None, mapping: dict | None = None) -> _FakePipe:
        self._ops.append(("hset", key, field, value, mapping))
        return self

    def execute(self) -> list[int]:
        for op in self._ops:
            if op[0] == "geoadd":
                _, key, (lng, lat, member) = op
                self._store.geo.setdefault(key, {})[member] = (float(lat), float(lng))
            elif op[0] == "hset":
                _, key, field, value, mapping = op
                target = self._store.hashes.setdefault(key, {})
                if mapping is not None:
                    for k, v in mapping.items():
                        target[str(k)] = str(v)
                elif field is not None and value is not None:
                    target[str(field)] = str(value)
        self._ops.clear()
        return []


class _FakeGeoRedis:
    """Minimal in-memory Redis subset supporting GEO, hashes, and no-op pub/sub."""

    def __init__(self) -> None:
        self.geo: dict[str, dict[str, tuple[float, float]]] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.kv: dict[str, str] = {}

    def pipeline(self, transaction: bool = False) -> _FakePipe:
        del transaction
        return _FakePipe(self)

    def geosearch(
        self,
        key: str,
        longitude: float,
        latitude: float,
        radius: float,
        unit: str = "km",
        withdist: bool = False,
        withcoord: bool = False,
        sort: str | None = None,
        count: int | None = None,
    ) -> list:
        del unit
        entries = self.geo.get(key, {})
        results: list[tuple[str, float, tuple[float, float]]] = []
        for member, (mlat, mlng) in entries.items():
            dlat = math.radians(mlat - latitude)
            dlng = math.radians(mlng - longitude)
            a = (
                math.sin(dlat / 2) ** 2
                + math.cos(math.radians(latitude))
                * math.cos(math.radians(mlat))
                * math.sin(dlng / 2) ** 2
            )
            dist = 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))
            if dist <= radius:
                results.append((member, dist, (mlng, mlat)))
        if sort == "ASC":
            results.sort(key=lambda item: item[1])
        if count is not None:
            results = results[:count]
        if withdist and withcoord:
            return results
        if withdist:
            return [(m, d) for m, d, _ in results]
        return [m for m, _, _ in results]

    def geopos(self, key: str, *members: str) -> list[tuple[float, float] | None]:
        bucket = self.geo.get(key, {})
        out: list[tuple[float, float] | None] = []
        for member in members:
            coords = bucket.get(member)
            if coords is None:
                out.append(None)
            else:
                lat, lng = coords
                out.append((lng, lat))
        return out

    def hmget(self, key: str, fields: list[str]) -> list[str | None]:
        bucket = self.hashes.get(key, {})
        return [bucket.get(f) for f in fields]

    def hgetall(self, key: str) -> dict[str, str]:
        return dict(self.hashes.get(key, {}))

    def hget(self, key: str, field: str) -> str | None:
        return self.hashes.get(key, {}).get(field)

    def hset(self, key: str, field: str | None = None, value: str | None = None, mapping: dict | None = None) -> int:
        bucket = self.hashes.setdefault(key, {})
        if mapping is not None:
            for k, v in mapping.items():
                bucket[str(k)] = str(v)
            return len(mapping)
        if field is not None and value is not None:
            bucket[str(field)] = str(value)
            return 1
        return 0

    def get(self, key: str) -> str | None:
        return self.kv.get(key)

    def set(self, key: str, value: str, nx: bool = False, ex: int | None = None) -> bool:
        del ex
        if nx and key in self.kv:
            return False
        self.kv[key] = value
        return True

    def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if key in self.kv:
                del self.kv[key]
                removed += 1
        return removed

    def publish(self, channel: str, message: str) -> int:
        del channel, message
        return 0

    def xadd(self, *args, **kwargs) -> str:
        del args, kwargs
        return "1-0"

    def expire(self, *args, **kwargs) -> bool:
        del args, kwargs
        return True


_TEST_DEMO_PASSWORDS: dict[str, str] = {
    "DEMO_CUSTOMER_PASSWORD": "test-only-customer-pw-9472",
    "DEMO_RESTAURANT_PASSWORD": "test-only-restaurant-pw-8361",
    "DEMO_RIDER_PASSWORD": "test-only-rider-pw-7250",
    "DEMO_ADMIN_PASSWORD": "test-only-admin-pw-6149",
}


def _demo_creds() -> dict[str, tuple[str, str]]:
    return {u.key: (u.email, _TEST_DEMO_PASSWORDS[u.password_env]) for u in DEMO_USERS}


@pytest.fixture(autouse=True)
def _set_test_demo_password_env(monkeypatch) -> None:
    for env_name, env_val in _TEST_DEMO_PASSWORDS.items():
        monkeypatch.setenv(env_name, env_val)


@pytest.fixture
def demo_env(tmp_path: Path) -> Generator[dict, None, None]:
    db_file = tmp_path / "demo_seed_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _fk(conn, _rec) -> None:
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    redis = _FakeGeoRedis()
    settings = Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="test",
        DEBUG=False,
        DATABASE_URL=f"sqlite:///{db_file.as_posix()}",
        REDIS_URL="redis://localhost:6379/15",
        JWT_SECRET_KEY="demo-test-only-jwt-secret-key-with-sufficient-entropy",
        PAYMENT_WEBHOOK_SECRET="demo-test-only-webhook-secret-value",
        CORS_ORIGINS="http://localhost:5173",
        EVAL_ACTORS_ENABLED=False,
        RIDER_PRESENCE_SWEEPER_ENABLED=False,
    )
    app = create_app(settings=settings)

    def _get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_redis] = lambda: redis

    try:
        yield {
            "client": TestClient(app),
            "sf": session_factory,
            "settings": settings,
            "redis": redis,
        }
    finally:
        engine.dispose()


def test_seed_demo_is_idempotent(demo_env: dict) -> None:
    sf = demo_env["sf"]
    settings = demo_env["settings"]
    redis = demo_env["redis"]

    with sf() as db:
        first = seed_demo(db, settings=settings, redis_client=redis)
        assert first["users_created"] == 8
        assert first["restaurants_created"] == 3
        assert first["menu_items_created"] == 12
        assert first["orders_created"] == 9
        assert first["payments_created"] == 9
        assert first["outbox_events_created"] == 1
        assert first["support_conversations_created"] == 1
        assert first["redis_geo_seeded"] == 2

        counts_after_first = {
            "users": db.scalar(select(func.count(User.id))),
            "restaurants": db.scalar(select(func.count(Restaurant.id))),
            "menu_items": db.scalar(select(func.count(MenuItem.id))),
            "riders": db.scalar(select(func.count(RiderProfile.id))),
            "orders": db.scalar(select(func.count(Order.id))),
            "order_items": db.scalar(select(func.count(OrderItem.id))),
            "history": db.scalar(select(func.count(OrderStatusHistory.id))),
            "payments": db.scalar(select(func.count(Payment.id))),
            "offers": db.scalar(select(func.count(DispatchOffer.id))),
            "outbox": db.scalar(select(func.count(DispatchOutboxEvent.id))),
            "convs": db.scalar(select(func.count(SupportConversation.id))),
            "msgs": db.scalar(select(func.count(SupportMessage.id))),
        }

        second = seed_demo(db, settings=settings, redis_client=redis)
        assert second["users_created"] == 0
        assert second["users_existing"] == 8
        assert second["restaurants_created"] == 0
        assert second["menu_items_created"] == 0
        assert second["orders_created"] == 0
        assert second["orders_existing"] == 9

        counts_after_second = {
            "users": db.scalar(select(func.count(User.id))),
            "restaurants": db.scalar(select(func.count(Restaurant.id))),
            "menu_items": db.scalar(select(func.count(MenuItem.id))),
            "riders": db.scalar(select(func.count(RiderProfile.id))),
            "orders": db.scalar(select(func.count(Order.id))),
            "order_items": db.scalar(select(func.count(OrderItem.id))),
            "history": db.scalar(select(func.count(OrderStatusHistory.id))),
            "payments": db.scalar(select(func.count(Payment.id))),
            "offers": db.scalar(select(func.count(DispatchOffer.id))),
            "outbox": db.scalar(select(func.count(DispatchOutboxEvent.id))),
            "convs": db.scalar(select(func.count(SupportConversation.id))),
            "msgs": db.scalar(select(func.count(SupportMessage.id))),
        }
        assert counts_after_second == counts_after_first


def test_seed_demo_does_not_overwrite_existing_user_password(demo_env: dict) -> None:
    sf = demo_env["sf"]
    settings = demo_env["settings"]
    custom_pw = "ExistingCustomPass!999"

    with sf() as db:
        db.add(
            User(
                full_name="Existing Customer",
                email="customer.demo@tomatolive.dev",
                phone_number="+919999999999",
                password_hash=hash_password(custom_pw),
                role=UserRole.CUSTOMER,
                account_status=AccountStatus.ACTIVE,
            )
        )
        db.commit()

        seed_demo(db, settings=settings, redis_client=None)

        user = db.scalar(select(User).where(User.email == "customer.demo@tomatolive.dev"))
        assert user is not None
        assert verify_password(custom_pw, user.password_hash) is True
        assert verify_password(_TEST_DEMO_PASSWORDS["DEMO_CUSTOMER_PASSWORD"], user.password_hash) is False


def test_seed_demo_requires_env_passwords_and_strong_prod_length(demo_env: dict, monkeypatch) -> None:
    sf = demo_env["sf"]
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)

    with sf() as db:
        with pytest.raises(RuntimeError, match="DEMO_ADMIN_PASSWORD"):
            seed_demo(db, settings=demo_env["settings"], redis_client=None)

    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "short-pw1!")
    prod_settings = demo_env["settings"].model_copy(update={"environment": "production"})
    with sf() as db:
        with pytest.raises(RuntimeError, match="at least 12 characters"):
            seed_demo(db, settings=prod_settings, redis_client=None, confirm_production=True)


def test_seed_demo_production_guard_and_safe_reset(demo_env: dict) -> None:
    sf = demo_env["sf"]
    prod_settings = demo_env["settings"].model_copy(update={"environment": "production"})

    with sf() as db:
        with pytest.raises(RuntimeError, match="confirm-production"):
            seed_demo(db, settings=prod_settings, redis_client=None)

        with pytest.raises(RuntimeError, match="confirm-production-reset"):
            reset_demo_orders(db, settings=prod_settings, confirm_production=True)

        # Create a non-demo user that must remain untouched during --reset.
        non_demo = User(
            full_name="Real User",
            email="real.customer@example.com",
            phone_number="+919888888888",
            password_hash=hash_password("RealPass!2026"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        db.add(non_demo)
        db.commit()

        seed_demo(db, settings=demo_env["settings"], redis_client=None)
        assert db.scalar(select(func.count(Order.id))) == 9

        reset_summary = reset_demo_orders(db, settings=demo_env["settings"])
        assert reset_summary["orders_deleted"] == 9
        assert db.scalar(select(func.count(Order.id))) == 0
        assert db.scalar(select(User).where(User.email == "real.customer@example.com")) is not None

        # Re-seeding restores all demo orders cleanly.
        reseed = seed_demo(db, settings=demo_env["settings"], redis_client=None)
        assert reseed["orders_created"] == 9


def test_demo_accounts_login_rbac_and_eval_disabled(demo_env: dict) -> None:
    client: TestClient = demo_env["client"]
    sf = demo_env["sf"]
    creds = _demo_creds()

    with sf() as db:
        seed_demo(db, settings=demo_env["settings"], redis_client=demo_env["redis"])

    tokens: dict[str, str] = {}
    for role_key in ("customer", "restaurant", "rider", "admin"):
        email, password = creds[role_key]
        resp = client.post("/api/auth/login", json={"email": email, "password": password})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["user"]["role"] == role_key
        tokens[role_key] = data["access_token"]

    # RBAC checks: only admin can access /api/admin/overview.
    for non_admin in ("customer", "restaurant", "rider"):
        r = client.get(
            "/api/admin/overview",
            headers={"Authorization": f"Bearer {tokens[non_admin]}"},
        )
        assert r.status_code == 403

    admin_overview = client.get(
        "/api/admin/overview",
        headers={"Authorization": f"Bearer {tokens['admin']}"},
    )
    assert admin_overview.status_code == 200
    body = admin_overview.json()
    assert body["users"]["total"] == 8
    assert body["restaurants"]["open"] == 3
    assert body["orders"]["total"] == 9
    assert body["payments"]["total"] == 9
    assert body["riders"]["by_availability"]["available"] == 2
    assert body["features"]["eval_actors_enabled"] is False

    # Customer sees all 9 demo orders and 3 open restaurants.
    cust_headers = {"Authorization": f"Bearer {tokens['customer']}"}
    assert len(client.get("/api/restaurants", headers=cust_headers).json()["items"]) == 3
    assert client.get("/api/orders", headers=cust_headers).json()["total"] == 9

    # Restaurant owner only sees orders belonging to Saffron Spice Kitchen (7 of 9).
    rest_headers = {"Authorization": f"Bearer {tokens['restaurant']}"}
    rest_orders = client.get("/api/orders", headers=rest_headers).json()
    assert rest_orders["total"] == 7

    # Rider cannot list collection endpoint /api/orders.
    rider_headers = {"Authorization": f"Bearer {tokens['rider']}"}
    assert client.get("/api/orders", headers=rider_headers).status_code == 403
    rider_me = client.get("/api/riders/me", headers=rider_headers)
    assert rider_me.status_code == 200
    assert rider_me.json()["profile"]["current_active_order_count"] == 2

    # Evaluator endpoint stays strictly disabled (404).
    assert client.post("/api/eval/actors", json={"riders": 1}).status_code == 404


def test_demo_admin_is_read_only_and_isolated_from_non_demo_data(demo_env: dict) -> None:
    client: TestClient = demo_env["client"]
    sf = demo_env["sf"]
    creds = _demo_creds()

    with sf() as db:
        seed_demo(db, settings=demo_env["settings"], redis_client=demo_env["redis"])
        real_customer = User(
            full_name="Real Private Customer",
            email="private.real@example.com",
            phone_number="+919777777777",
            password_hash=hash_password("PrivateCust!9999"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        db.add(real_customer)
        db.flush()
        saffron = db.scalar(select(Restaurant).where(Restaurant.name == "Saffron Spice Kitchen"))
        assert saffron is not None
        menu_item = db.scalar(select(MenuItem).where(MenuItem.restaurant_id == saffron.id))
        assert menu_item is not None
        real_order = Order(
            customer_user_id=real_customer.id,
            restaurant_id=saffron.id,
            order_status=OrderStatus.PENDING,
            subtotal=menu_item.price,
            delivery_fee=Decimal("40.00"),
            total=menu_item.price + Decimal("40.00"),
            delivery_address="99 Private Residence, Bengaluru",
            delivery_latitude=Decimal("12.970000"),
            delivery_longitude=Decimal("77.640000"),
            idempotency_key="real-customer-order-001",
        )
        db.add(real_order)
        db.flush()
        real_order_id = str(real_order.id)
        db.add(
            OrderItem(
                order_id=real_order.id,
                menu_item_id=menu_item.id,
                quantity=1,
                unit_price=menu_item.price,
                item_subtotal=menu_item.price,
            )
        )
        real_conv = SupportConversation(
            customer_user_id=real_customer.id,
            order_id=real_order.id,
        )
        db.add(real_conv)
        db.flush()
        real_conv_id = str(real_conv.id)
        db.add(
            SupportMessage(
                conversation_id=real_conv.id,
                sender_role="customer",
                content="Private message from real customer",
                order_id=real_order.id,
            )
        )
        real_admin = User(
            full_name="Real Ops Admin",
            email="ops.admin@example.com",
            phone_number="+919666666666",
            password_hash=hash_password("RealOpsAdmin!9999"),
            role=UserRole.ADMIN,
            account_status=AccountStatus.ACTIVE,
        )
        db.add(real_admin)
        db.commit()

    # Login as read-only demo admin.
    d_email, d_pw = creds["admin"]
    demo_token = client.post("/api/auth/login", json={"email": d_email, "password": d_pw}).json()["access_token"]
    demo_h = {"Authorization": f"Bearer {demo_token}"}

    # Aggregate overview remains readable (zero PII/secrets).
    assert client.get("/api/admin/overview", headers=demo_h).status_code == 200

    # All mutating actions are blocked for the demo admin (403).
    assert (
        client.post(f"/api/orders/{real_order_id}/status", headers=demo_h, json={"status": "cancelled"}).status_code
        == 403
    )
    assert (
        client.post("/api/support/ask", headers=demo_h, json={"question": "Test mutation", "order_id": real_order_id}).status_code
        == 403
    )
    assert (
        client.post(
            "/api/riders/00000000-0000-0000-0000-000000000001/location",
            headers=demo_h,
            json={"latitude": 12.97, "longitude": 77.64},
        ).status_code
        == 403
    )

    # Real customer orders, tracking, and support conversations are hidden from demo admin.
    demo_orders = client.get("/api/orders", headers=demo_h).json()
    assert demo_orders["total"] == 9
    assert all(o["id"] != real_order_id for o in demo_orders["items"])
    assert client.get(f"/api/orders/{real_order_id}", headers=demo_h).status_code == 404
    assert client.get(f"/api/orders/{real_order_id}/tracking", headers=demo_h).status_code == 404
    convs = client.get("/api/support/conversations", headers=demo_h).json()
    assert all(c["id"] != real_conv_id for c in convs)
    assert client.get(f"/api/support/conversations/{real_conv_id}", headers=demo_h).status_code == 404

    # Real admin account retains full access (authorization not weakened).
    real_token = client.post(
        "/api/auth/login",
        json={"email": "ops.admin@example.com", "password": "RealOpsAdmin!9999"},
    ).json()["access_token"]
    real_h = {"Authorization": f"Bearer {real_token}"}
    assert client.get("/api/orders", headers=real_h).json()["total"] == 10
    assert client.get(f"/api/orders/{real_order_id}", headers=real_h).status_code == 200
    assert client.get(f"/api/support/conversations/{real_conv_id}", headers=real_h).status_code == 200


def test_full_customer_restaurant_rider_delivery_workflow(demo_env: dict) -> None:
    """Verify end-to-end flow: order -> signed payment -> kitchen -> outbox -> dispatch -> delivery."""
    client: TestClient = demo_env["client"]
    sf = demo_env["sf"]
    redis: _FakeGeoRedis = demo_env["redis"]
    settings: Settings = demo_env["settings"]
    creds = _demo_creds()

    with sf() as db:
        seed_demo(db, settings=settings, redis_client=redis)

    def _login(key: str) -> dict[str, str]:
        email, password = creds[key]
        res = client.post("/api/auth/login", json={"email": email, "password": password})
        assert res.status_code == 200
        return {"Authorization": f"Bearer {res.json()['access_token']}"}

    cust_h = _login("customer")
    rest_h = _login("restaurant")
    rider_h = _login("rider")

    # 1. Customer places an order at Saffron Spice Kitchen.
    restaurants = client.get("/api/restaurants", headers=cust_h).json()["items"]
    saffron = next(r for r in restaurants if r["name"] == "Saffron Spice Kitchen")
    menu = client.get(f"/api/restaurants/{saffron['id']}/menu", headers=cust_h).json()["items"]
    dish = menu[0]

    create_resp = client.post(
        "/api/orders",
        headers={**cust_h, "Idempotency-Key": f"e2e-demo-{uuid.uuid4().hex[:8]}"},
        json={
            "restaurant_id": saffron["id"],
            "items": [{"menu_item_id": dish["id"], "quantity": 1}],
            "delivery_address": "42 Defense Colony, Indiranagar, Bengaluru",
            "delivery_latitude": "12.967500",
            "delivery_longitude": "77.637200",
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    order = create_resp.json()
    order_id = order["id"]

    # 2. Customer initiates payment; verify via signed webhook (works in production too).
    pay_resp = client.post("/api/payments/initiate", headers=cust_h, json={"order_id": order_id})
    assert pay_resp.status_code in (200, 201), pay_resp.text
    payment = pay_resp.json()

    webhook_body = json.dumps(
        {
            "id": f"evt-demo-{uuid.uuid4().hex[:10]}",
            "type": "payment.succeeded",
            "data": {
                "payment_id": payment["id"],
                "order_id": order_id,
                "provider_transaction_id": f"tx-demo-{uuid.uuid4().hex[:10]}",
                "amount": str(Decimal(str(order["total"]))),
            },
        }
    ).encode("utf-8")
    sig = sign_webhook_payload(webhook_body, settings.payment_webhook_secret)
    wh_resp = client.post(
        "/api/payments/webhook",
        content=webhook_body,
        headers={"Content-Type": "application/json", "X-Signature": sig},
    )
    assert wh_resp.status_code == 200, wh_resp.text

    # 3. Restaurant advances pending -> confirmed -> preparing -> ready_for_pickup.
    for target in ("confirmed", "preparing", "ready_for_pickup"):
        st_resp = client.post(
            f"/api/orders/{order_id}/status",
            headers=rest_h,
            json={"status": target},
        )
        assert st_resp.status_code == 200, st_resp.text
        assert st_resp.json()["order_status"] == target

    # Confirm order is NOT falsely assigned before the dispatch worker runs.
    with sf() as db:
        outbox_row = db.scalar(
            select(DispatchOutboxEvent).where(
                DispatchOutboxEvent.aggregate_id == uuid.UUID(order_id),
                DispatchOutboxEvent.event_type == "order_ready",
            )
        )
        assert outbox_row is not None
        assert outbox_row.status == OutboxEventStatus.PENDING
        db_order = db.get(Order, uuid.UUID(order_id))
        assert db_order is not None and db_order.order_status == OrderStatus.READY_FOR_PICKUP
        assert db_order.assigned_rider_id is None

        # 4. Run real dispatch job processor (same function invoked by dispatch_worker).
        # Place primary demo rider closest to Saffron Spice Kitchen.
        rider_me = client.get("/api/riders/me", headers=rider_h).json()["profile"]
        primary_rider_id = rider_me["id"]
        now_ts = time.time()
        redis.geo.setdefault(RIDER_GEO_KEY, {})[primary_rider_id] = (12.971900, 77.641160)
        redis.hashes.setdefault(RIDER_LAST_SEEN_KEY, {})[primary_rider_id] = str(now_ts)
        redis.hashes[_meta_key(primary_rider_id)] = {
            "rider_id": primary_rider_id,
            "lat": "12.971900",
            "lng": "77.641160",
            "recorded_at": "2026-12-27T08:00:00+00:00",
            "last_seen_ts": str(now_ts),
        }

        dispatch_result = process_dispatch_job(
            db,
            redis,
            job={
                "event_id": outbox_row.event_id,
                "event_type": outbox_row.event_type,
                "order_id": order_id,
            },
            settings=settings,
        )
        assert dispatch_result["outcome"] == "offer_created"
        assert str(dispatch_result["rider_id"]) == primary_rider_id

    # 5. Rider sees offer, accepts it, picks up, and delivers.
    offers_resp = client.get(f"/api/riders/{primary_rider_id}/offers", headers=rider_h)
    assert offers_resp.status_code == 200
    pending_offer = next(
        o for o in offers_resp.json()["offers"] if o["order_id"] == order_id and o["offer_status"] == "pending"
    )
    accept_resp = client.post(
        f"/api/riders/{primary_rider_id}/offers/{pending_offer['offer_id']}/accept",
        headers=rider_h,
    )
    assert accept_resp.status_code == 200, accept_resp.text

    for target in ("picked_up", "delivered"):
        r = client.post(
            f"/api/orders/{order_id}/status",
            headers=rider_h,
            json={"status": target},
        )
        assert r.status_code == 200, r.text
        assert r.json()["order_status"] == target

    # 6. Customer sees final DELIVERED status.
    final_order = client.get(f"/api/orders/{order_id}", headers=cust_h)
    assert final_order.status_code == 200
    assert final_order.json()["external_status"] == "DELIVERED"
