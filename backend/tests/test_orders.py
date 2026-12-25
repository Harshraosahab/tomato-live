"""Comprehensive Part 4 tests: order creation, idempotency, concurrency, state machine, and retrieval."""

import uuid
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config.settings import Settings
from app.core.security import create_access_token, hash_password
from app.database.redis import get_redis
from app.database.session import get_db
from app.main import create_app
from app.models import (
    AccountStatus,
    Base,
    IdempotencyRecord,
    MenuItem,
    Order,
    OrderStatus,
    OrderStatusHistory,
    Payment,
    PaymentStatus,
    Restaurant,
    RestaurantOperatingStatus,
    User,
    UserRole,
)


@pytest.fixture
def order_env(tmp_path: Path) -> Generator[dict, None, None]:
    """Create an isolated file-backed SQLite DB supporting real multi-thread sessions."""
    db_file = tmp_path / "orders_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_conn, _record) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()

    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)

    settings = Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="test",
        DEBUG=False,
        DATABASE_URL=f"sqlite:///{db_file.as_posix()}",
        REDIS_URL="redis://localhost:6379/15",
        JWT_SECRET_KEY="part4-test-only-jwt-secret-key-with-sufficient-entropy",
        JWT_ALGORITHM="HS256",
        ACCESS_TOKEN_EXPIRE_MINUTES=30,
        CORS_ORIGINS="http://localhost:5173",
    )

    app = create_app(settings=settings)

    def _override_get_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db

    class _NoOpStreamRedis:
        def xgroup_create(self, *args, **kwargs) -> None:
            return None

        def xadd(self, *args, **kwargs) -> str:
            return "1-0"

        def set(self, *args, **kwargs) -> bool:
            return True

        def get(self, *args, **kwargs) -> None:
            return None

        def expire(self, *args, **kwargs) -> bool:
            return True

        def publish(self, *args, **kwargs) -> int:
            return 0

        def xrange(self, *args, **kwargs) -> list:
            return []

        def xrevrange(self, *args, **kwargs) -> list:
            return []

    app.dependency_overrides[get_redis] = lambda: _NoOpStreamRedis()

    # Seed test actors and catalog data
    with session_factory() as db:
        customer = User(
            full_name="Customer One",
            email="cust1@example.com",
            phone_number="+919000000001",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        customer2 = User(
            full_name="Customer Two",
            email="cust2@example.com",
            phone_number="+919000000002",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        owner1 = User(
            full_name="Owner One",
            email="owner1@example.com",
            phone_number="+919000000003",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RESTAURANT,
            account_status=AccountStatus.ACTIVE,
        )
        owner2 = User(
            full_name="Owner Two",
            email="owner2@example.com",
            phone_number="+919000000004",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RESTAURANT,
            account_status=AccountStatus.ACTIVE,
        )
        rider = User(
            full_name="Rider One",
            email="rider1@example.com",
            phone_number="+919000000005",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        admin = User(
            full_name="Admin One",
            email="admin1@example.com",
            phone_number="+919000000006",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.ADMIN,
            account_status=AccountStatus.ACTIVE,
        )
        db.add_all([customer, customer2, owner1, owner2, rider, admin])
        db.flush()

        rest_open = Restaurant(
            owner_user_id=owner1.id,
            name="Tomato Bistro",
            description="Wood-fired pizza",
            address="10 MG Road, Bengaluru",
            latitude=Decimal("12.971599"),
            longitude=Decimal("77.594566"),
            operating_status=RestaurantOperatingStatus.OPEN,
        )
        rest_closed = Restaurant(
            owner_user_id=owner2.id,
            name="Closed Cafe",
            description="Not open",
            address="20 Church St, Bengaluru",
            latitude=Decimal("12.975000"),
            longitude=Decimal("77.600000"),
            operating_status=RestaurantOperatingStatus.CLOSED,
        )
        rest_other = Restaurant(
            owner_user_id=owner2.id,
            name="Spice Hub",
            description="Indian kitchen",
            address="30 Indiranagar, Bengaluru",
            latitude=Decimal("12.978000"),
            longitude=Decimal("77.640000"),
            operating_status=RestaurantOperatingStatus.OPEN,
        )
        db.add_all([rest_open, rest_closed, rest_other])
        db.flush()

        item_pizza = MenuItem(
            restaurant_id=rest_open.id,
            name="Margherita Pizza",
            description="Classic",
            price=Decimal("249.50"),
            is_available=True,
        )
        item_pasta = MenuItem(
            restaurant_id=rest_open.id,
            name="Arrabbiata Pasta",
            description="Spicy tomato",
            price=Decimal("180.25"),
            is_available=True,
        )
        item_unavailable = MenuItem(
            restaurant_id=rest_open.id,
            name="Seasonal Tart",
            description="Sold out",
            price=Decimal("150.00"),
            is_available=False,
        )
        item_other_rest = MenuItem(
            restaurant_id=rest_other.id,
            name="Paneer Tikka",
            description="Charcoal grilled",
            price=Decimal("220.00"),
            is_available=True,
        )
        db.add_all([item_pizza, item_pasta, item_unavailable, item_other_rest])
        db.commit()

        tokens = {
            "customer": create_access_token(customer.id, customer.role, settings)[0],
            "customer2": create_access_token(customer2.id, customer2.role, settings)[0],
            "owner1": create_access_token(owner1.id, owner1.role, settings)[0],
            "owner2": create_access_token(owner2.id, owner2.role, settings)[0],
            "rider": create_access_token(rider.id, rider.role, settings)[0],
            "admin": create_access_token(admin.id, admin.role, settings)[0],
        }
        ids = {
            "customer": customer.id,
            "customer2": customer2.id,
            "owner1": owner1.id,
            "owner2": owner2.id,
            "rest_open": str(rest_open.id),
            "rest_closed": str(rest_closed.id),
            "rest_other": str(rest_other.id),
            "item_pizza": str(item_pizza.id),
            "item_pasta": str(item_pasta.id),
            "item_unavailable": str(item_unavailable.id),
            "item_other_rest": str(item_other_rest.id),
        }

    with TestClient(app, raise_server_exceptions=False) as client:
        yield {
            "app": app,
            "client": client,
            "tokens": tokens,
            "ids": ids,
            "session_factory": session_factory,
        }

    engine.dispose()


def _auth(token: str, idem_key: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if idem_key is not None:
        headers["Idempotency-Key"] = idem_key
    return headers


def _order_payload(restaurant_id: str, items: list[dict], address: str = "45 Indiranagar Rd") -> dict:
    return {
        "restaurant_id": restaurant_id,
        "items": items,
        "delivery_address": address,
        "delivery_latitude": "12.978369",
        "delivery_longitude": "77.640836",
    }


# ---------------------------------------------------------------------------
# Restaurant & Menu Read APIs
# ---------------------------------------------------------------------------

def test_restaurant_and_menu_endpoints_return_only_open_and_available(order_env: dict) -> None:
    client = order_env["client"]
    ids = order_env["ids"]

    r = client.get("/api/restaurants")
    assert r.status_code == 200
    names = {item["name"] for item in r.json()["items"]}
    assert "Tomato Bistro" in names
    assert "Spice Hub" in names
    assert "Closed Cafe" not in names

    menu_r = client.get(f"/api/restaurants/{ids['rest_open']}/menu")
    assert menu_r.status_code == 200
    item_names = {item["name"] for item in menu_r.json()["items"]}
    assert item_names == {"Margherita Pizza", "Arrabbiata Pasta"}

    closed_r = client.get(f"/api/restaurants/{ids['rest_closed']}/menu")
    assert closed_r.status_code == 404


# ---------------------------------------------------------------------------
# Order Creation (Scenarios 1-10)
# ---------------------------------------------------------------------------

def test_order_creation_valid_and_authoritative_pricing(order_env: dict) -> None:
    client, tokens, ids = order_env["client"], order_env["tokens"], order_env["ids"]

    # Scenario 1, 8, 9, 10, 25: client attempts to spoof price=0.01 and total=0.01
    payload = _order_payload(
        ids["rest_open"],
        [
            {"menu_item_id": ids["item_pizza"], "quantity": 2, "price": "0.01"},
            {"menu_item_id": ids["item_pasta"], "quantity": 1, "unit_price": "0.01"},
        ],
    )
    payload["total"] = "0.01"

    resp = client.post(
        "/api/orders",
        json=payload,
        headers=_auth(tokens["customer"], "idem-valid-001"),
    )
    assert resp.status_code == 201
    body = resp.json()
    assert "id" in body and body["status"] == "pending" and "total" in body
    # 2 * 249.50 + 1 * 180.25 = 679.25 subtotal + 40.00 delivery = 719.25
    assert Decimal(str(body["subtotal"])) == Decimal("679.25")
    assert Decimal(str(body["delivery_fee"])) == Decimal("40.00")
    assert Decimal(str(body["total"])) == Decimal("719.25")
    subtotals = {it["menu_item_id"]: Decimal(str(it["item_subtotal"])) for it in body["items"]}
    assert subtotals[ids["item_pizza"]] == Decimal("499.00")
    assert subtotals[ids["item_pasta"]] == Decimal("180.25")


def test_order_creation_validation_errors(order_env: dict) -> None:
    client, tokens, ids = order_env["client"], order_env["tokens"], order_env["ids"]
    headers = _auth(tokens["customer"], "idem-err-1")

    # 2. Restaurant does not exist
    r = client.post(
        "/api/orders",
        json=_order_payload(str(uuid.uuid4()), [{"menu_item_id": ids["item_pizza"], "quantity": 1}]),
        headers=_auth(tokens["customer"], "idem-no-rest"),
    )
    assert r.status_code == 404

    # 3. Menu item does not exist
    r = client.post(
        "/api/orders",
        json=_order_payload(ids["rest_open"], [{"menu_item_id": str(uuid.uuid4()), "quantity": 1}]),
        headers=_auth(tokens["customer"], "idem-no-item"),
    )
    assert r.status_code == 404

    # 4. Menu item belongs to another restaurant
    r = client.post(
        "/api/orders",
        json=_order_payload(ids["rest_open"], [{"menu_item_id": ids["item_other_rest"], "quantity": 1}]),
        headers=_auth(tokens["customer"], "idem-wrong-rest"),
    )
    assert r.status_code == 400

    # 5. Unavailable (closed) restaurant
    r = client.post(
        "/api/orders",
        json=_order_payload(ids["rest_closed"], [{"menu_item_id": ids["item_other_rest"], "quantity": 1}]),
        headers=_auth(tokens["customer"], "idem-closed-rest"),
    )
    assert r.status_code == 409

    # 6. Unavailable menu item
    r = client.post(
        "/api/orders",
        json=_order_payload(ids["rest_open"], [{"menu_item_id": ids["item_unavailable"], "quantity": 1}]),
        headers=headers,
    )
    assert r.status_code == 409

    # 7. Zero / negative quantity rejected
    for bad_qty in (0, -3):
        r = client.post(
            "/api/orders",
            json=_order_payload(ids["rest_open"], [{"menu_item_id": ids["item_pizza"], "quantity": bad_qty}]),
            headers=_auth(tokens["customer"], f"idem-bad-qty-{bad_qty}"),
        )
        assert r.status_code == 422


# ---------------------------------------------------------------------------
# Idempotency (Scenarios 11-15)
# ---------------------------------------------------------------------------

def test_idempotency_missing_replay_conflict_and_failed_request_cleanup(order_env: dict) -> None:
    client, tokens, ids, sf = (
        order_env["client"],
        order_env["tokens"],
        order_env["ids"],
        order_env["session_factory"],
    )

    payload = _order_payload(ids["rest_open"], [{"menu_item_id": ids["item_pizza"], "quantity": 1}])

    # 11. Missing Idempotency-Key rejected
    missing = client.post("/api/orders", json=payload, headers=_auth(tokens["customer"]))
    assert missing.status_code == 400

    # 12. Same key + same payload replays original order
    first = client.post("/api/orders", json=payload, headers=_auth(tokens["customer"], "idem-replay-1"))
    assert first.status_code == 201
    second = client.post("/api/orders", json=payload, headers=_auth(tokens["customer"], "idem-replay-1"))
    assert second.status_code == 200
    assert second.headers.get("X-Idempotent-Replay") == "true"
    assert second.json()["id"] == first.json()["id"]

    # 13. Same key + different payload returns 409 Conflict
    diff_payload = _order_payload(ids["rest_open"], [{"menu_item_id": ids["item_pizza"], "quantity": 2}])
    conflict = client.post("/api/orders", json=diff_payload, headers=_auth(tokens["customer"], "idem-replay-1"))
    assert conflict.status_code == 409

    # 15. Failed order creation does not leave an incomplete idempotency record
    failed = client.post(
        "/api/orders",
        json=_order_payload(ids["rest_open"], [{"menu_item_id": ids["item_unavailable"], "quantity": 1}]),
        headers=_auth(tokens["customer"], "idem-retry-after-fail"),
    )
    assert failed.status_code == 409
    with sf() as db:
        leftover = db.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.idempotency_key == "idem-retry-after-fail"
            )
        )
        assert leftover is None

    # Same key succeeds cleanly when retried with valid payload
    retried = client.post(
        "/api/orders",
        json=payload,
        headers=_auth(tokens["customer"], "idem-retry-after-fail"),
    )
    assert retried.status_code == 201


def test_idempotency_concurrent_duplicate_requests_create_single_order(order_env: dict) -> None:
    # Scenario 14: real concurrent HTTP requests across threads hitting separate DB sessions
    app, tokens, ids, sf = (
        order_env["app"],
        order_env["tokens"],
        order_env["ids"],
        order_env["session_factory"],
    )
    payload = _order_payload(ids["rest_open"], [{"menu_item_id": ids["item_pizza"], "quantity": 1}])
    headers = _auth(tokens["customer"], "idem-concurrent-99")

    def _send_request(_i: int):
        with TestClient(app, raise_server_exceptions=False) as local_client:
            return local_client.post("/api/orders", json=payload, headers=headers)

    with ThreadPoolExecutor(max_workers=5) as pool:
        responses = list(pool.map(_send_request, range(5)))

    assert all(r.status_code in (200, 201) for r in responses)
    order_ids = {r.json()["id"] for r in responses}
    assert len(order_ids) == 1

    with sf() as db:
        order_count = db.scalar(select(func.count(Order.id)).where(Order.idempotency_key == "idem-concurrent-99"))
        assert order_count == 1


# ---------------------------------------------------------------------------
# Order State Machine & Concurrency (Scenarios 16-21)
# ---------------------------------------------------------------------------

def test_order_state_machine_transitions_history_and_rbac(order_env: dict) -> None:
    client, tokens, ids, sf = (
        order_env["client"],
        order_env["tokens"],
        order_env["ids"],
        order_env["session_factory"],
    )
    created = client.post(
        "/api/orders",
        json=_order_payload(ids["rest_open"], [{"menu_item_id": ids["item_pizza"], "quantity": 1}]),
        headers=_auth(tokens["customer"], "idem-sm-1"),
    ).json()
    order_id = created["id"]

    # 19. Customer cannot update restaurant-controlled status
    cust_try = client.post(
        f"/api/orders/{order_id}/status",
        json={"status": "CONFIRMED"},
        headers=_auth(tokens["customer"]),
    )
    assert cust_try.status_code == 403

    # Rider cannot update order status
    rider_try = client.post(
        f"/api/orders/{order_id}/status",
        json={"status": "CONFIRMED"},
        headers=_auth(tokens["rider"]),
    )
    assert rider_try.status_code == 403

    # 20. Another restaurant owner cannot update this restaurant's order
    other_try = client.post(
        f"/api/orders/{order_id}/status",
        json={"status": "CONFIRMED"},
        headers=_auth(tokens["owner2"]),
    )
    assert other_try.status_code == 404

    # 17. Invalid transition rejected (pending -> ready_for_pickup)
    bad = client.post(
        f"/api/orders/{order_id}/status",
        json={"status": "ready_for_pickup"},
        headers=_auth(tokens["owner1"]),
    )
    assert bad.status_code == 409

    # Mandatory Part 5 rule: cannot confirm order while payment is pending
    unpaid_confirm = client.post(
        f"/api/orders/{order_id}/status",
        json={"status": "CONFIRMED"},
        headers=_auth(tokens["owner1"]),
    )
    assert unpaid_confirm.status_code == 409

    # Record verified successful payment for the order so restaurant can accept it
    with sf() as db:
        db.add(
            Payment(
                order_id=uuid.UUID(order_id),
                payment_provider="sandbox",
                provider_transaction_id=f"tx_{order_id}",
                amount=Decimal(str(created["total"])),
                payment_status=PaymentStatus.SUCCESSFUL,
            )
        )
        db.commit()

    # 16. Valid transitions: pending -> confirmed -> preparing -> ready_for_pickup
    for next_status in ("CONFIRMED", "preparing", "READY_FOR_PICKUP"):
        ok = client.post(
            f"/api/orders/{order_id}/status",
            json={"status": next_status},
            headers=_auth(tokens["owner1"]),
        )
        assert ok.status_code == 200
        assert ok.json()["status"] == next_status.lower()

    # Future rider/dispatch transitions are NOT allowed in Part 4
    disallowed_future = client.post(
        f"/api/orders/{order_id}/status",
        json={"status": "picked_up"},
        headers=_auth(tokens["admin"]),
    )
    assert disallowed_future.status_code == 409

    # 18. Verify status history audit log
    with sf() as db:
        entries = db.scalars(
            select(OrderStatusHistory)
            .where(OrderStatusHistory.order_id == uuid.UUID(order_id))
            .order_by(OrderStatusHistory.created_at.asc())
        ).all()
        assert [(e.previous_status, e.new_status) for e in entries] == [
            (None, OrderStatus.PENDING),
            (OrderStatus.PENDING, OrderStatus.CONFIRMED),
            (OrderStatus.CONFIRMED, OrderStatus.PREPARING),
            (OrderStatus.PREPARING, OrderStatus.READY_FOR_PICKUP),
        ]


def test_concurrent_conflicting_status_updates_preserve_integrity(order_env: dict) -> None:
    # Scenario 21: racing two identical transitions from PENDING -> CONFIRMED;
    # regardless of thread interleaving, only one may succeed and write history.
    app, client, tokens, ids, sf = (
        order_env["app"],
        order_env["client"],
        order_env["tokens"],
        order_env["ids"],
        order_env["session_factory"],
    )
    order_id = client.post(
        "/api/orders",
        json=_order_payload(ids["rest_open"], [{"menu_item_id": ids["item_pizza"], "quantity": 1}]),
        headers=_auth(tokens["customer"], "idem-sm-race"),
    ).json()["id"]

    with sf() as db:
        db.add(
            Payment(
                order_id=uuid.UUID(order_id),
                payment_provider="sandbox",
                provider_transaction_id=f"tx_race_{order_id}",
                amount=Decimal("289.50"),
                payment_status=PaymentStatus.SUCCESSFUL,
            )
        )
        db.commit()

    def _transition(target: str) -> int:
        with TestClient(app, raise_server_exceptions=False) as local_client:
            r = local_client.post(
                f"/api/orders/{order_id}/status",
                json={"status": target},
                headers=_auth(tokens["owner1"]),
            )
            return r.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_transition, ["confirmed", "confirmed"]))

    assert sorted(results) == [200, 409]
    with sf() as db:
        entries = db.scalars(
            select(OrderStatusHistory)
            .where(OrderStatusHistory.order_id == uuid.UUID(order_id))
            .order_by(OrderStatusHistory.created_at.asc())
        ).all()
        # Exactly 2 rows: initial PENDING + the single winning CONFIRMED transition
        assert [(e.previous_status, e.new_status) for e in entries] == [
            (None, OrderStatus.PENDING),
            (OrderStatus.PENDING, OrderStatus.CONFIRMED),
        ]


# ---------------------------------------------------------------------------
# Order Retrieval Scoping (Scenarios 22-25)
# ---------------------------------------------------------------------------

def test_order_retrieval_ownership_and_scoping(order_env: dict) -> None:
    client, tokens, ids = order_env["client"], order_env["tokens"], order_env["ids"]

    c1_order = client.post(
        "/api/orders",
        json=_order_payload(ids["rest_open"], [{"menu_item_id": ids["item_pizza"], "quantity": 1}]),
        headers=_auth(tokens["customer"], "idem-list-c1"),
    ).json()
    c2_order = client.post(
        "/api/orders",
        json=_order_payload(ids["rest_other"], [{"menu_item_id": ids["item_other_rest"], "quantity": 1}]),
        headers=_auth(tokens["customer2"], "idem-list-c2"),
    ).json()

    # 22. Customer sees only their own orders
    c1_list = client.get("/api/orders", headers=_auth(tokens["customer"]))
    assert c1_list.status_code == 200
    assert {o["id"] for o in c1_list.json()["items"]} == {c1_order["id"]}

    # 23. Restaurant sees only its own restaurant's orders
    o1_list = client.get("/api/orders", headers=_auth(tokens["owner1"]))
    assert o1_list.status_code == 200
    assert {o["id"] for o in o1_list.json()["items"]} == {c1_order["id"]}

    # Rider blocked from listing unrelated orders
    assert client.get("/api/orders", headers=_auth(tokens["rider"])).status_code == 403

    # 24. Unauthorized order details return 404 without leaking existence
    assert client.get(f"/api/orders/{c2_order['id']}", headers=_auth(tokens["customer"])).status_code == 404
    assert client.get(f"/api/orders/{c2_order['id']}", headers=_auth(tokens["owner1"])).status_code == 404
    assert client.get(f"/api/orders/{c1_order['id']}", headers=_auth(tokens["rider"])).status_code == 404

    # Admin can inspect all orders
    admin_list = client.get("/api/orders", headers=_auth(tokens["admin"]))
    assert admin_list.status_code == 200
    assert {c1_order["id"], c2_order["id"]}.issubset({o["id"] for o in admin_list.json()["items"]})
