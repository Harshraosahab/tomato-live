"""Comprehensive Part 5 tests: payment initiation, HMAC-SHA256 webhooks, idempotency, and PostgreSQL concurrency."""

import json
import time
import uuid
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, event, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config.settings import Settings, get_settings
from app.core.security import create_access_token, hash_password
from app.database.session import get_db
from app.main import create_app
from app.models import (
    AccountStatus,
    Base,
    MenuItem,
    Order,
    OrderItem,
    OrderStatus,
    OrderStatusHistory,
    Payment,
    PaymentStatus,
    Restaurant,
    RestaurantOperatingStatus,
    User,
    UserRole,
    WebhookEvent,
    WebhookProcessingStatus,
)
from app.services.payment_service import sign_webhook_payload

TEST_WEBHOOK_SECRET = "test-webhook-secret-for-unit-tests-only"


@pytest.fixture
def pay_env(tmp_path: Path) -> Generator[dict, None, None]:
    """Isolated file-backed SQLite DB for fast payment/webhook unit & integration tests."""
    db_file = tmp_path / "payments_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _configure(dbapi_conn, _record) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()

    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)

    settings = Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="development",
        DEBUG=False,
        DATABASE_URL=f"sqlite:///{db_file.as_posix()}",
        REDIS_URL="redis://localhost:6379/15",
        JWT_SECRET_KEY="part5-test-only-jwt-secret-key-with-sufficient-entropy",
        JWT_ALGORITHM="HS256",
        ACCESS_TOKEN_EXPIRE_MINUTES=30,
        PAYMENT_WEBHOOK_SECRET=TEST_WEBHOOK_SECRET,
        WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS=300,
        CORS_ORIGINS="http://localhost:5173",
    )

    app = create_app(settings=settings)

    def _override_db() -> Generator[Session, None, None]:
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db

    with sf() as db:
        customer = User(
            full_name="Pay Customer",
            email="pay_c1@example.com",
            phone_number="+919000000011",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        other_customer = User(
            full_name="Other Customer",
            email="pay_c2@example.com",
            phone_number="+919000000012",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        owner = User(
            full_name="Rest Owner",
            email="pay_owner@example.com",
            phone_number="+919000000013",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RESTAURANT,
            account_status=AccountStatus.ACTIVE,
        )
        rider = User(
            full_name="Pay Rider",
            email="pay_rider@example.com",
            phone_number="+919000000014",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        db.add_all([customer, other_customer, owner, rider])
        db.flush()

        rest = Restaurant(
            owner_user_id=owner.id,
            name="Pay Bistro",
            address="1 Test Road",
            latitude=Decimal("12.971599"),
            longitude=Decimal("77.594566"),
            operating_status=RestaurantOperatingStatus.OPEN,
        )
        db.add(rest)
        db.flush()

        item = MenuItem(
            restaurant_id=rest.id,
            name="Signature Dish",
            price=Decimal("460.00"),
            is_available=True,
        )
        db.add(item)
        db.flush()

        order = Order(
            customer_user_id=customer.id,
            restaurant_id=rest.id,
            order_status=OrderStatus.PENDING,
            subtotal=Decimal("460.00"),
            delivery_fee=Decimal("40.00"),
            total=Decimal("500.00"),
            delivery_address="10 MG Road",
            delivery_latitude=Decimal("12.978000"),
            delivery_longitude=Decimal("77.640000"),
            idempotency_key="idem-pay-1",
        )
        cancelled_order = Order(
            customer_user_id=customer.id,
            restaurant_id=rest.id,
            order_status=OrderStatus.CANCELLED,
            subtotal=Decimal("460.00"),
            delivery_fee=Decimal("40.00"),
            total=Decimal("500.00"),
            delivery_address="10 MG Road",
            delivery_latitude=Decimal("12.978000"),
            delivery_longitude=Decimal("77.640000"),
            idempotency_key="idem-pay-cancelled",
        )
        db.add_all([order, cancelled_order])
        db.flush()
        db.add(OrderStatusHistory(order_id=order.id, previous_status=None, new_status=OrderStatus.PENDING, changed_by_user_id=customer.id))
        db.commit()

        tokens = {
            "customer": create_access_token(customer.id, customer.role, settings)[0],
            "other_customer": create_access_token(other_customer.id, other_customer.role, settings)[0],
            "owner": create_access_token(owner.id, owner.role, settings)[0],
            "rider": create_access_token(rider.id, rider.role, settings)[0],
        }
        ids = {
            "order": str(order.id),
            "cancelled_order": str(cancelled_order.id),
        }

    with TestClient(app, raise_server_exceptions=False) as client:
        yield {"app": app, "client": client, "tokens": tokens, "ids": ids, "sf": sf, "settings": settings}

    engine.dispose()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _send_signed_webhook(
    client: TestClient,
    payload: dict,
    *,
    secret: str = TEST_WEBHOOK_SECRET,
    timestamp: int | None = None,
    sig_override: str | None = None,
):
    raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if sig_override is not None:
        headers["X-Signature"] = sig_override
    else:
        headers["X-Signature"] = sign_webhook_payload(raw_body, secret, timestamp=timestamp)
    return client.post("/api/payments/webhook", content=raw_body, headers=headers)


# ---------------------------------------------------------------------------
# SQLite Payment Initiation & Authorization Tests
# ---------------------------------------------------------------------------

def test_payment_initiation_server_amount_and_reuse_pending(pay_env: dict) -> None:
    client, tokens, ids = pay_env["client"], pay_env["tokens"], pay_env["ids"]

    # Spoofed amount=1 is ignored; server uses DB order.total (500.00)
    r1 = client.post(
        "/api/payments/initiate",
        json={"order_id": ids["order"], "amount": "1.00", "payment_status": "successful"},
        headers=_auth(tokens["customer"]),
    )
    assert r1.status_code == 201
    b1 = r1.json()
    assert Decimal(str(b1["amount"])) == Decimal("500.00")
    assert b1["payment_status"] == "pending"
    assert b1["is_sandbox"] is True

    # Re-initiating while pending returns same payment (200) instead of duplicate row
    r2 = client.post(
        "/api/payments/initiate",
        json={"order_id": ids["order"]},
        headers=_auth(tokens["customer"]),
    )
    assert r2.status_code == 200
    assert r2.json()["id"] == b1["id"]


def test_payment_authorization_and_invalid_states(pay_env: dict) -> None:
    client, tokens, ids = pay_env["client"], pay_env["tokens"], pay_env["ids"]

    # Unauthenticated rejected
    assert client.post("/api/payments/initiate", json={"order_id": ids["order"]}).status_code == 401
    # Rider / restaurant cannot initiate customer payment
    assert client.post("/api/payments/initiate", json={"order_id": ids["order"]}, headers=_auth(tokens["rider"])).status_code == 403
    assert client.post("/api/payments/initiate", json={"order_id": ids["order"]}, headers=_auth(tokens["owner"])).status_code == 403
    # Another customer gets 404 (no leak)
    assert client.post("/api/payments/initiate", json={"order_id": ids["order"]}, headers=_auth(tokens["other_customer"])).status_code == 404
    assert client.get(f"/api/payments/orders/{ids['order']}", headers=_auth(tokens["other_customer"])).status_code == 404
    # Cancelled order rejected with 409
    assert client.post("/api/payments/initiate", json={"order_id": ids["cancelled_order"]}, headers=_auth(tokens["customer"])).status_code == 409


# ---------------------------------------------------------------------------
# SQLite Webhook Signature, Timestamp & Payload Validation Tests
# ---------------------------------------------------------------------------

def test_webhook_signature_and_timestamp_validations(pay_env: dict) -> None:
    client, ids = pay_env["client"], pay_env["ids"]
    payload = {"id": "evt_sig_1", "type": "payment.succeeded", "data": {"order_id": ids["order"], "amount": 500}}

    # Missing signature header
    r_missing = client.post("/api/payments/webhook", json=payload)
    assert r_missing.status_code == 401

    # Invalid signature (wrong secret)
    assert _send_signed_webhook(client, payload, secret="wrong_secret").status_code == 401

    # Malformed timestamp
    assert _send_signed_webhook(client, payload, sig_override="t=notanumber,v1=" + "a" * 64).status_code == 401

    # Expired timestamp (10 minutes old)
    old_ts = int(time.time()) - 600
    assert _send_signed_webhook(client, payload, timestamp=old_ts).status_code == 401

    # Future timestamp (10 minutes ahead)
    future_ts = int(time.time()) + 600
    assert _send_signed_webhook(client, payload, timestamp=future_ts).status_code == 401

    # Tampered raw body (signed with different spacing/value)
    raw_valid = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sig = sign_webhook_payload(raw_valid, TEST_WEBHOOK_SECRET)
    tampered = json.dumps({**payload, "data": {"order_id": ids["order"], "amount": 1}}, separators=(",", ":")).encode("utf-8")
    r_tampered = client.post("/api/payments/webhook", content=tampered, headers={"Content-Type": "application/json", "X-Signature": sig})
    assert r_tampered.status_code == 401


def test_webhook_invalid_payload_and_amount_mismatch_rollback(pay_env: dict) -> None:
    client, ids, sf = pay_env["client"], pay_env["ids"], pay_env["sf"]

    # Missing required fields
    bad_payload = {"id": "evt_bad_1", "type": "payment.succeeded", "data": {"order_id": ids["order"]}}
    assert _send_signed_webhook(client, bad_payload).status_code == 400

    # Malformed JSON
    raw_bad = b"{not-json"
    sig = sign_webhook_payload(raw_bad, TEST_WEBHOOK_SECRET)
    r_json = client.post("/api/payments/webhook", content=raw_bad, headers={"Content-Type": "application/json", "X-Signature": sig})
    assert r_json.status_code == 400

    # Amount mismatch rolls back WebhookEvent claim and leaves payment untouched
    mismatch = {"id": "evt_mismatch", "type": "payment.succeeded", "data": {"order_id": ids["order"], "amount": 499}}
    assert _send_signed_webhook(client, mismatch).status_code == 400
    with sf() as db:
        assert db.scalar(select(WebhookEvent).where(WebhookEvent.provider_event_id == "evt_mismatch")) is None
        assert db.scalar(select(func.count(Payment.id)).where(Payment.order_id == uuid.UUID(ids["order"]))) == 0


# ---------------------------------------------------------------------------
# Payment Success / Failure, State Machine Gate & Duplicate Delivery Tests
# ---------------------------------------------------------------------------

def test_failed_payment_blocks_order_acceptance_and_success_unlocks_it(pay_env: dict) -> None:
    client, tokens, ids, sf = pay_env["client"], pay_env["tokens"], pay_env["ids"], pay_env["sf"]

    # Initiate pending payment
    init = client.post("/api/payments/initiate", json={"order_id": ids["order"]}, headers=_auth(tokens["customer"])).json()
    assert init["payment_status"] == "pending"

    # Restaurant cannot accept while pending
    assert client.post(f"/api/orders/{ids['order']}/status", json={"status": "confirmed"}, headers=_auth(tokens["owner"])).status_code == 409

    # Signed payment.failed webhook
    fail_evt = {"id": "evt_fail_1", "type": "payment.failed", "data": {"order_id": ids["order"], "amount": 500}}
    r_fail = _send_signed_webhook(client, fail_evt)
    assert r_fail.status_code == 200
    assert r_fail.json()["payment_status"] == "failed"

    # Restaurant still cannot accept after failed payment
    assert client.post(f"/api/orders/{ids['order']}/status", json={"status": "confirmed"}, headers=_auth(tokens["owner"])).status_code == 409

    # Signed payment.succeeded webhook (exact evaluator contract — no extra mandatory fields)
    ok_evt = {"id": "evt_ok_1", "type": "payment.succeeded", "data": {"order_id": ids["order"], "amount": 500}}
    r_ok = _send_signed_webhook(client, ok_evt)
    assert r_ok.status_code == 200
    assert r_ok.json()["status"] == "processed"
    assert r_ok.json()["payment_status"] == "successful"

    # Duplicate delivery of same event ID returns 200 duplicate with no side effects
    r_dup = _send_signed_webhook(client, ok_evt)
    assert r_dup.status_code == 200
    assert r_dup.json()["status"] == "duplicate"
    assert r_dup.headers.get("X-Webhook-Duplicate") == "true"

    # Late out-of-order payment.failed event cannot downgrade paid order
    late_fail = {"id": "evt_late_fail", "type": "payment.failed", "data": {"order_id": ids["order"], "amount": 500}}
    r_late = _send_signed_webhook(client, late_fail)
    assert r_late.status_code == 200
    assert r_late.json()["status"] == "ignored"
    assert r_late.json()["payment_status"] == "successful"

    # Restaurant can NOW accept/confirm the order
    confirm = client.post(f"/api/orders/{ids['order']}/status", json={"status": "confirmed"}, headers=_auth(tokens["owner"]))
    assert confirm.status_code == 200
    assert confirm.json()["status"] == "confirmed"
    assert confirm.json()["payment_status"] == "successful"

    # Cannot re-initiate payment once paid
    assert client.post("/api/payments/initiate", json={"order_id": ids["order"]}, headers=_auth(tokens["customer"])).status_code == 409

    # Exactly 1 payment row and 2 OrderStatusHistory rows (initial pending + confirmed)
    with sf() as db:
        assert db.scalar(select(func.count(Payment.id)).where(Payment.order_id == uuid.UUID(ids["order"]))) == 1
        assert db.scalar(select(func.count(OrderStatusHistory.id)).where(OrderStatusHistory.order_id == uuid.UUID(ids["order"]))) == 2


def test_sandbox_simulate_routes_through_verified_webhook(pay_env: dict) -> None:
    client, tokens, ids = pay_env["client"], pay_env["tokens"], pay_env["ids"]
    payment = client.post("/api/payments/initiate", json={"order_id": ids["order"]}, headers=_auth(tokens["customer"])).json()

    sim = client.post(
        f"/api/payments/{payment['id']}/sandbox-simulate",
        json={"outcome": "succeeded"},
        headers=_auth(tokens["customer"]),
    )
    assert sim.status_code == 200
    assert sim.json()["payment_status"] == "successful"

    # Re-simulating a succeeded payment is rejected with 409
    assert client.post(
        f"/api/payments/{payment['id']}/sandbox-simulate",
        json={"outcome": "succeeded"},
        headers=_auth(tokens["customer"]),
    ).status_code == 409


# ---------------------------------------------------------------------------
# REAL PostgreSQL Concurrent Webhook Test (tomato_live)
# ---------------------------------------------------------------------------

def _postgres_available() -> tuple[bool, str]:
    try:
        settings = get_settings()
        if not settings.database_url.startswith("postgresql"):
            return False, "Non-PostgreSQL DATABASE_URL"
        eng = create_engine(settings.database_url, connect_args={"connect_timeout": 2})
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        eng.dispose()
        return True, settings.database_url
    except Exception as exc:
        return False, type(exc).__name__


@pytest.mark.integration
def test_postgresql_concurrent_duplicate_webhook_delivery() -> None:
    """REAL PostgreSQL test: 6 simultaneous identical signed webhooks create exactly 1 WebhookEvent & 1 Payment."""
    available, db_url_or_err = _postgres_available()
    if not available:
        pytest.skip(f"Live PostgreSQL unavailable: {db_url_or_err}")

    pg_engine = create_engine(db_url_or_err, pool_size=8, max_overflow=4)
    pg_sf = sessionmaker(bind=pg_engine, expire_on_commit=False, class_=Session)

    suffix = uuid.uuid4().hex[:10]
    event_id = f"evt_pg_conc_{suffix}"
    created_ids: dict[str, uuid.UUID] = {}

    pg_settings = Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="development",
        DEBUG=False,
        DATABASE_URL=db_url_or_err,
        PAYMENT_WEBHOOK_SECRET=TEST_WEBHOOK_SECRET,
        WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS=300,
    )
    app = create_app(settings=pg_settings)

    def _override_pg_db() -> Generator[Session, None, None]:
        db = pg_sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_pg_db

    try:
        with pg_sf() as db:
            cust = User(
                full_name="PG Conc Customer",
                email=f"pg_cust_{suffix}@example.com",
                phone_number="+919999999901",
                password_hash=hash_password("Pass1234!"),
                role=UserRole.CUSTOMER,
                account_status=AccountStatus.ACTIVE,
            )
            owner = User(
                full_name="PG Conc Owner",
                email=f"pg_owner_{suffix}@example.com",
                phone_number="+919999999902",
                password_hash=hash_password("Pass1234!"),
                role=UserRole.RESTAURANT,
                account_status=AccountStatus.ACTIVE,
            )
            db.add_all([cust, owner])
            db.flush()
            rest = Restaurant(
                owner_user_id=owner.id,
                name=f"PG Test Rest {suffix}",
                address="PG Test Address",
                latitude=Decimal("12.971599"),
                longitude=Decimal("77.594566"),
                operating_status=RestaurantOperatingStatus.OPEN,
            )
            db.add(rest)
            db.flush()
            order = Order(
                customer_user_id=cust.id,
                restaurant_id=rest.id,
                order_status=OrderStatus.PENDING,
                subtotal=Decimal("460.00"),
                delivery_fee=Decimal("40.00"),
                total=Decimal("500.00"),
                delivery_address="PG Test Delivery",
                delivery_latitude=Decimal("12.978000"),
                delivery_longitude=Decimal("77.640000"),
                idempotency_key=f"pg-idem-{suffix}",
            )
            db.add(order)
            db.commit()

            created_ids = {"cust": cust.id, "owner": owner.id, "rest": rest.id, "order": order.id}

        payload = {
            "id": event_id,
            "type": "payment.succeeded",
            "data": {"order_id": str(created_ids["order"]), "amount": 500},
        }
        raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        sig = sign_webhook_payload(raw_body, TEST_WEBHOOK_SECRET)

        def _send(_i: int):
            with TestClient(app, raise_server_exceptions=False) as local_client:
                return local_client.post(
                    "/api/payments/webhook",
                    content=raw_body,
                    headers={"Content-Type": "application/json", "X-Signature": sig},
                )

        with ThreadPoolExecutor(max_workers=6) as pool:
            responses = list(pool.map(_send, range(6)))

        assert all(r.status_code == 200 for r in responses)
        statuses = [r.json()["status"] for r in responses]
        assert statuses.count("processed") == 1
        assert statuses.count("duplicate") == 5

        with pg_sf() as db:
            evt_count = db.scalar(
                select(func.count(WebhookEvent.id)).where(WebhookEvent.provider_event_id == event_id)
            )
            pay_count = db.scalar(
                select(func.count(Payment.id)).where(Payment.order_id == created_ids["order"])
            )
            assert evt_count == 1
            assert pay_count == 1
    finally:
        # Clean up ONLY the isolated test rows created by this test run.
        with pg_sf() as db:
            db.execute(delete(WebhookEvent).where(WebhookEvent.provider_event_id == event_id))
            if "order" in created_ids:
                db.execute(delete(Payment).where(Payment.order_id == created_ids["order"]))
                db.execute(delete(OrderStatusHistory).where(OrderStatusHistory.order_id == created_ids["order"]))
                db.execute(delete(OrderItem).where(OrderItem.order_id == created_ids["order"]))
                db.execute(delete(Order).where(Order.id == created_ids["order"]))
            if "rest" in created_ids:
                db.execute(delete(Restaurant).where(Restaurant.id == created_ids["rest"]))
            if "cust" in created_ids:
                db.execute(delete(User).where(User.id == created_ids["cust"]))
            if "owner" in created_ids:
                db.execute(delete(User).where(User.id == created_ids["owner"]))
            db.commit()
        pg_engine.dispose()
