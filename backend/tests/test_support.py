"""Comprehensive Part 10 tests: AI order support API, tool allowlist, auth, delay classification, LLM fallback, and persistence."""

import json
import uuid
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, event, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config.settings import Settings, get_settings
from app.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from app.core.security import create_access_token, hash_password
from app.database.redis import get_redis
from app.database.session import get_db
from app.main import create_app
from app.models import (
    AccountStatus,
    Base,
    DispatchOffer,
    DispatchOfferStatus,
    Order,
    OrderStatus,
    OrderStatusHistory,
    Payment,
    PaymentStatus,
    Restaurant,
    RestaurantOperatingStatus,
    RiderAvailability,
    RiderProfile,
    SupportConversation,
    SupportMessage,
    User,
    UserRole,
    VehicleType,
)
from app.schemas.support import DelayCategory
from app.services.delay_classification_service import classify_delivery_delay
from app.services.support_tool_service import execute_support_tool


class FakeSupportRedis:
    """Minimal in-memory Redis supporting Part 6/9 location reads for support ETA tests."""

    def __init__(self) -> None:
        self.geo: dict[str, dict[str, tuple[float, float]]] = {}
        self.hashes: dict[str, dict[str, str]] = {}

    def set_rider_location(self, rider_id: uuid.UUID, lat: float, lng: float, ts: float) -> None:
        rid = str(rider_id)
        self.geo.setdefault("riders:geo", {})[rid] = (lng, lat)
        self.hashes.setdefault("riders:last_seen", {})[rid] = str(ts)
        self.hashes[f"rider:location:{rid}"] = {
            "rider_id": rid,
            "lat": str(lat),
            "lng": str(lng),
            "recorded_at": datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
            "last_seen_ts": str(ts),
        }

    def geopos(self, key: str, member: str):
        pos = self.geo.get(key, {}).get(str(member))
        return [pos] if pos else [None]

    def hget(self, key: str, field: str) -> str | None:
        return self.hashes.get(key, {}).get(str(field))

    def hgetall(self, key: str) -> dict[str, str]:
        return dict(self.hashes.get(key, {}))

    def xrevrange(self, *args, **kwargs) -> list:
        return []


@pytest.fixture
def support_env(tmp_path: Path) -> Generator[dict, None, None]:
    db_file = tmp_path / "support_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_conn, _record) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    fake_redis = FakeSupportRedis()

    settings = Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="test",
        DEBUG=False,
        DATABASE_URL=f"sqlite:///{db_file.as_posix()}",
        REDIS_URL="redis://localhost:6379/15",
        JWT_SECRET_KEY="part10-test-only-jwt-secret-key-with-sufficient-entropy",
        JWT_ALGORITHM="HS256",
        ACCESS_TOKEN_EXPIRE_MINUTES=30,
        CORS_ORIGINS="http://localhost:5173",
        AI_API_KEY="",
        AI_PROVIDER="auto",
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
    app.dependency_overrides[get_redis] = lambda: fake_redis

    now = datetime.now(timezone.utc)
    with sf() as db:
        customer = User(
            full_name="Alice PrivateName",
            email="alice.private@example.com",
            phone_number="+919876500001",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        other_customer = User(
            full_name="Bob Other",
            email="bob.private@example.com",
            phone_number="+919876500002",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        owner = User(
            full_name="Owner One",
            email="owner.private@example.com",
            phone_number="+919876500003",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RESTAURANT,
            account_status=AccountStatus.ACTIVE,
        )
        other_owner = User(
            full_name="Owner Two",
            email="owner2.private@example.com",
            phone_number="+919876500004",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RESTAURANT,
            account_status=AccountStatus.ACTIVE,
        )
        rider_u = User(
            full_name="Charlie Rider PrivateName",
            email="charlie.rider.private@example.com",
            phone_number="+919876500005",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        other_rider_u = User(
            full_name="Dan Unrelated",
            email="dan.private@example.com",
            phone_number="+919876500006",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        admin_u = User(
            full_name="Admin User",
            email="admin@example.com",
            phone_number="+919876500007",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.ADMIN,
            account_status=AccountStatus.ACTIVE,
        )
        db.add_all([customer, other_customer, owner, other_owner, rider_u, other_rider_u, admin_u])
        db.flush()

        rp = RiderProfile(
            user_id=rider_u.id,
            vehicle_type=VehicleType.MOTORCYCLE,
            availability_status=RiderAvailability.BUSY,
            current_active_order_count=1,
            max_order_capacity=2,
        )
        other_rp = RiderProfile(
            user_id=other_rider_u.id,
            vehicle_type=VehicleType.SCOOTER,
            availability_status=RiderAvailability.AVAILABLE,
        )
        rest = Restaurant(
            owner_user_id=owner.id,
            name="Curry Express",
            address="Church Street, Bengaluru",
            latitude=Decimal("12.975000"),
            longitude=Decimal("77.605000"),
            operating_status=RestaurantOperatingStatus.OPEN,
        )
        db.add_all([rp, other_rp, rest])
        db.flush()

        order_assigned = Order(
            customer_user_id=customer.id,
            restaurant_id=rest.id,
            assigned_rider_id=rp.id,
            order_status=OrderStatus.ASSIGNED,
            delivery_address="Koramangala 4th Block",
            delivery_latitude=Decimal("12.935200"),
            delivery_longitude=Decimal("77.624500"),
            subtotal=Decimal("300.00"),
            delivery_fee=Decimal("40.00"),
            total=Decimal("340.00"),
            idempotency_key=f"idem-sup-1-{uuid.uuid4().hex}",
            created_at=now - timedelta(minutes=25),
            updated_at=now - timedelta(minutes=2),
        )
        order_payment_pending = Order(
            customer_user_id=other_customer.id,
            restaurant_id=rest.id,
            order_status=OrderStatus.PENDING,
            delivery_address="HSR Layout",
            delivery_latitude=Decimal("12.912100"),
            delivery_longitude=Decimal("77.644600"),
            subtotal=Decimal("180.00"),
            delivery_fee=Decimal("40.00"),
            total=Decimal("220.00"),
            idempotency_key=f"idem-sup-2-{uuid.uuid4().hex}",
            created_at=now - timedelta(minutes=10),
        )
        db.add_all([order_assigned, order_payment_pending])
        db.flush()

        db.add(
            Payment(
                order_id=order_assigned.id,
                payment_provider="sandbox_local",
                provider_transaction_id="SECRET_TX_DO_NOT_EXPOSE_12345",
                amount=Decimal("340.00"),
                payment_status=PaymentStatus.SUCCESSFUL,
            )
        )
        db.add(
            OrderStatusHistory(
                order_id=order_assigned.id,
                previous_status=OrderStatus.READY_FOR_PICKUP,
                new_status=OrderStatus.ASSIGNED,
                changed_by_user_id=rider_u.id,
                created_at=now - timedelta(minutes=2),
            )
        )
        db.commit()

        fake_redis.set_rider_location(rp.id, 12.968, 77.600, now.timestamp())

        def _hdr(u: User) -> dict[str, str]:
            tok, _ = create_access_token(u.id, u.role, settings)
            return {"Authorization": f"Bearer {tok}"}

        yield {
            "app": app,
            "client": TestClient(app),
            "sf": sf,
            "redis": fake_redis,
            "settings": settings,
            "now": now,
            "users": {
                "customer": customer,
                "other_customer": other_customer,
                "owner": owner,
                "other_owner": other_owner,
                "rider": rider_u,
                "other_rider": other_rider_u,
                "admin": admin_u,
            },
            "headers": {
                "customer": _hdr(customer),
                "other_customer": _hdr(other_customer),
                "owner": _hdr(owner),
                "other_owner": _hdr(other_owner),
                "rider": _hdr(rider_u),
                "other_rider": _hdr(other_rider_u),
                "admin": _hdr(admin_u),
            },
            "rp": rp,
            "other_rp": other_rp,
            "rest": rest,
            "order_assigned": order_assigned,
            "order_payment_pending": order_payment_pending,
        }
    engine.dispose()


def test_support_auth_matrix_and_no_pii_leak(support_env: dict) -> None:
    """Tests 1–6 & 20: Full role auth matrix, 401 unauth, and zero PII/secret leak."""
    c: TestClient = support_env["client"]
    h = support_env["headers"]
    oid = support_env["order_assigned"].id

    # 2. Unauthenticated -> 401
    assert c.post("/api/support/ask", json={"question": "Where is my order?"}).status_code == 401

    # 1. Customer owns order -> 200
    r_cust = c.post(
        "/api/support/ask",
        json={"question": "Where is my order?", "order_id": str(oid)},
        headers=h["customer"],
    )
    assert r_cust.status_code == 200
    body = r_cust.json()
    assert body["order_id"] == str(oid)
    assert body["order_status"] == "assigned"
    assert body["external_status"] == "READY"
    assert body["grounded_in_order_data"] is True
    assert body["provider"] == "deterministic_fallback"
    assert body["eta"] is not None and body["eta"]["is_approximate"] is True
    assert "get_order_tracking" in body["tools_used"]

    # 20. No PII or payment secrets exposed anywhere
    raw = json.dumps(body)
    for forbidden in (
        "alice.private@example.com",
        "charlie.rider.private@example.com",
        "+919876500001",
        "+919876500005",
        "PrivateName",
        "SECRET_TX_DO_NOT_EXPOSE_12345",
        "password_hash",
    ):
        assert forbidden not in raw

    # 3. Other customer cannot access -> 404
    assert (
        c.post(
            "/api/support/ask",
            json={"question": "Where is my order?", "order_id": str(oid)},
            headers=h["other_customer"],
        ).status_code
        == 404
    )

    # 4. Restaurant owns -> 200; unrelated restaurant -> 404
    assert (
        c.post(
            "/api/support/ask",
            json={"question": "Status?", "order_id": str(oid)},
            headers=h["owner"],
        ).status_code
        == 200
    )
    assert (
        c.post(
            "/api/support/ask",
            json={"question": "Status?", "order_id": str(oid)},
            headers=h["other_owner"],
        ).status_code
        == 404
    )

    # 5. Assigned rider -> 200; unrelated rider -> 403
    assert (
        c.post(
            "/api/support/ask",
            json={"question": "Status?", "order_id": str(oid)},
            headers=h["rider"],
        ).status_code
        == 200
    )
    assert (
        c.post(
            "/api/support/ask",
            json={"question": "Status?", "order_id": str(oid)},
            headers=h["other_rider"],
        ).status_code
        == 403
    )

    # 6. Admin -> 200
    assert (
        c.post(
            "/api/support/ask",
            json={"question": "Status?", "order_id": str(oid)},
            headers=h["admin"],
        ).status_code
        == 200
    )


def test_delay_classifications_and_eta_grounding(support_env: dict) -> None:
    """Tests 7–12: 'Why is my order late?', WAITING_FOR_RIDER, PAYMENT_PENDING, UNKNOWN, and Part 9 ETA."""
    c: TestClient = support_env["client"]
    h = support_env["headers"]
    sf = support_env["sf"]
    settings: Settings = support_env["settings"]
    now: datetime = support_env["now"]

    # 10. PAYMENT_PENDING classification via API
    r_pay = c.post(
        "/api/support/ask",
        json={"question": "Why is my order late?", "order_id": str(support_env["order_payment_pending"].id)},
        headers=h["other_customer"],
    )
    assert r_pay.status_code == 200
    assert r_pay.json()["delay_classification"]["category"] == DelayCategory.PAYMENT_PENDING.value

    # 9. WAITING_FOR_RIDER classification when ready_for_pickup & recently transitioned
    with sf() as db:
        o_wait = Order(
            customer_user_id=support_env["users"]["other_customer"].id,
            restaurant_id=support_env["rest"].id,
            order_status=OrderStatus.READY_FOR_PICKUP,
            delivery_address="BTM Layout",
            delivery_latitude=Decimal("12.916600"),
            delivery_longitude=Decimal("77.610100"),
            subtotal=Decimal("200.00"),
            delivery_fee=Decimal("40.00"),
            total=Decimal("240.00"),
            idempotency_key=f"idem-wait-{uuid.uuid4().hex}",
            created_at=now - timedelta(minutes=15),
            updated_at=now - timedelta(minutes=1),
        )
        db.add(o_wait)
        db.flush()
        db.add(
            OrderStatusHistory(
                order_id=o_wait.id,
                previous_status=OrderStatus.PREPARING,
                new_status=OrderStatus.READY_FOR_PICKUP,
                changed_by_user_id=support_env["users"]["owner"].id,
                created_at=now - timedelta(minutes=1),
            )
        )
        db.commit()
        wait_id = o_wait.id

    r_wait = c.post(
        "/api/support/ask",
        json={"question": "Why is my order late?", "order_id": str(wait_id)},
        headers=h["other_customer"],
    )
    assert r_wait.status_code == 200
    assert r_wait.json()["delay_classification"]["category"] == DelayCategory.WAITING_FOR_RIDER.value

    # 8. RIDER_ASSIGNMENT_DELAY when offer was rejected
    with sf() as db:
        db.add(
            DispatchOffer(
                order_id=wait_id,
                rider_id=support_env["other_rp"].id,
                offer_status=DispatchOfferStatus.REJECTED,
                expires_at=now - timedelta(seconds=30),
            )
        )
        db.commit()
    r_assign_delay = c.post(
        "/api/support/ask",
        json={"question": "Why is my order late?", "order_id": str(wait_id)},
        headers=h["other_customer"],
    )
    assert r_assign_delay.status_code == 200
    assert r_assign_delay.json()["delay_classification"]["category"] == DelayCategory.RIDER_ASSIGNMENT_DELAY.value

    # 11. UNKNOWN when order / evidence is missing
    unk = classify_delivery_delay(
        None,
        payment_status=None,
        dispatch_info=None,
        tracking_snapshot=None,
        settings=settings,
        now=now,
    )
    assert unk.category == DelayCategory.UNKNOWN
    assert unk.confidence == 0.0

    # 12. ETA grounded via Part 9 tracking service
    r_eta = c.post(
        "/api/support/ask",
        json={"question": "What is my estimated delivery time?", "order_id": str(support_env["order_assigned"].id)},
        headers=h["customer"],
    )
    assert r_eta.status_code == 200
    assert r_eta.json()["eta"]["method"] == "haversine_straight_line_estimate"
    assert r_eta.json()["eta"]["is_approximate"] is True


def test_tool_allowlist_argument_validation_and_authorization(support_env: dict) -> None:
    """Tests 13–14: Explicit tool allowlist, extra-arg rejection, and auth inside tool layer."""
    sf = support_env["sf"]
    redis = support_env["redis"]
    settings = support_env["settings"]
    oid = support_env["order_assigned"].id

    with sf() as db:
        # Disallowed tool name rejected
        with pytest.raises(ForbiddenError):
            execute_support_tool(
                "run_shell_command",
                {"order_id": str(oid)},
                db=db,
                redis=redis,
                actor=support_env["users"]["customer"],
                settings=settings,
            )

        # Extra/invalid arguments rejected
        with pytest.raises(BadRequestError):
            execute_support_tool(
                "get_order_status",
                {"order_id": str(oid), "sql": "SELECT * FROM users"},
                db=db,
                redis=redis,
                actor=support_env["users"]["customer"],
                settings=settings,
            )
        with pytest.raises(BadRequestError):
            execute_support_tool(
                "get_order_status",
                {"order_id": "not-a-uuid"},
                db=db,
                redis=redis,
                actor=support_env["users"]["customer"],
                settings=settings,
            )

        # Unauthorized tool call rejected
        with pytest.raises(NotFoundError):
            execute_support_tool(
                "get_payment_status",
                {"order_id": str(oid)},
                db=db,
                redis=redis,
                actor=support_env["users"]["other_customer"],
                settings=settings,
            )


def test_llm_timeout_malformed_output_and_fallback(support_env: dict) -> None:
    """Tests 15–17: Fallback works without key, on timeout, and on malformed LLM output."""
    c: TestClient = support_env["client"]
    h = support_env["headers"]
    oid = str(support_env["order_assigned"].id)

    # Override settings with a fake non-placeholder key to exercise external LLM code path
    llm_settings = support_env["settings"].model_copy(
        update={"ai_api_key": "test-non-placeholder-key", "ai_provider": "openai_compatible"}
    )
    support_env["app"].dependency_overrides[get_settings] = lambda: llm_settings

    # 16. LLM timeout falls back cleanly without failing request
    with patch("app.services.ai_provider_service.httpx.Client") as mock_cls:
        mock_client = MagicMock()
        mock_client.post.side_effect = httpx.ReadTimeout("timeout")
        mock_cls.return_value.__enter__.return_value = mock_client
        r_to = c.post(
            "/api/support/ask",
            json={"question": "Where is my order?", "order_id": oid},
            headers=h["customer"],
        )
    assert r_to.status_code == 200
    assert r_to.json()["provider"] == "deterministic_fallback"
    assert r_to.json()["grounded_in_order_data"] is True

    # 17. Malformed LLM JSON falls back cleanly
    with patch("app.services.ai_provider_service.httpx.Client") as mock_cls:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"unexpected": "schema"}
        mock_client = MagicMock()
        mock_client.post.return_value = mock_resp
        mock_cls.return_value.__enter__.return_value = mock_client
        r_bad = c.post(
            "/api/support/ask",
            json={"question": "Where is my order?", "order_id": oid},
            headers=h["customer"],
        )
    assert r_bad.status_code == 200
    assert r_bad.json()["provider"] == "deterministic_fallback"

    support_env["app"].dependency_overrides[get_settings] = lambda: support_env["settings"]


def test_conversation_persistence_ownership_and_clarification(support_env: dict) -> None:
    """Tests 18–19: Persisted conversation history, ownership enforcement, and multi-order clarification."""
    c: TestClient = support_env["client"]
    h = support_env["headers"]
    oid = support_env["order_assigned"].id

    # Multi-turn conversation persisted across requests
    r1 = c.post(
        "/api/support/ask",
        json={"question": "Where is my order?", "order_id": str(oid)},
        headers=h["customer"],
    )
    assert r1.status_code == 200
    conv_id = r1.json()["conversation_id"]

    r2 = c.post(
        "/api/support/ask",
        json={"question": "Is my payment successful?", "conversation_id": conv_id},
        headers=h["customer"],
    )
    assert r2.status_code == 200
    assert r2.json()["conversation_id"] == conv_id
    assert "successful" in r2.json()["answer"].lower()

    # Load history
    detail = c.get(f"/api/support/conversations/{conv_id}", headers=h["customer"])
    assert detail.status_code == 200
    assert len(detail.json()["messages"]) == 4  # 2 user + 2 assistant

    # Other customer cannot read or append to someone else's conversation (404)
    assert c.get(f"/api/support/conversations/{conv_id}", headers=h["other_customer"]).status_code == 404
    assert (
        c.post(
            "/api/support/ask",
            json={"question": "Leak it", "conversation_id": conv_id},
            headers=h["other_customer"],
        ).status_code
        == 404
    )

    # Multiple active orders without order_id asks for clarification instead of guessing
    with support_env["sf"]() as db:
        db.add(
            Order(
                customer_user_id=support_env["users"]["customer"].id,
                restaurant_id=support_env["rest"].id,
                order_status=OrderStatus.PREPARING,
                delivery_address="Jayanagar",
                delivery_latitude=Decimal("12.925000"),
                delivery_longitude=Decimal("77.593800"),
                subtotal=Decimal("150.00"),
                delivery_fee=Decimal("40.00"),
                total=Decimal("190.00"),
                idempotency_key=f"idem-clarify-{uuid.uuid4().hex}",
            )
        )
        db.commit()

    r_clarify = c.post(
        "/api/support/ask",
        json={"question": "Where is my order?"},
        headers=h["customer"],
    )
    assert r_clarify.status_code == 200
    assert r_clarify.json()["needs_clarification"] is True
    assert len(r_clarify.json()["candidate_order_ids"]) == 2
    assert r_clarify.json()["grounded_in_order_data"] is False


@pytest.mark.integration
def test_live_pg_support_conversation_persistence() -> None:
    """Verify real PostgreSQL `support_conversations` + `support_messages` schema and cleanup."""
    base = get_settings()
    if not base.database_url.startswith("postgresql"):
        pytest.skip("DATABASE_URL is not PostgreSQL; skipping live Part 10 PG test.")

    engine = create_engine(base.database_url, pool_pre_ping=True, connect_args={"connect_timeout": 2})
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        engine.dispose()
        pytest.skip(f"Live PostgreSQL unavailable: {type(exc).__name__}")

    sf = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    created: dict[str, uuid.UUID] = {}
    try:
        suffix = uuid.uuid4().hex[:10]
        with sf() as db:
            u = User(
                full_name="Live Support User",
                email=f"p10-{suffix}@example.com",
                phone_number=f"+914{suffix[:9]}",
                password_hash=hash_password("Pass1234!"),
                role=UserRole.CUSTOMER,
                account_status=AccountStatus.ACTIVE,
            )
            db.add(u)
            db.flush()
            conv = SupportConversation(customer_user_id=u.id)
            db.add(conv)
            db.flush()
            msg = SupportMessage(
                conversation_id=conv.id,
                sender_role="user",
                content="Where is my order?",
                tools_used=[],
                grounded_in_order_data=False,
                provider="user",
            )
            db.add(msg)
            db.commit()
            created = {"u": u.id, "conv": conv.id}

        with sf() as db:
            loaded = db.scalars(
                select(SupportMessage).where(SupportMessage.conversation_id == created["conv"])
            ).all()
            assert len(loaded) == 1
            assert loaded[0].content == "Where is my order?"
    finally:
        if created:
            with sf() as db:
                db.execute(delete(SupportConversation).where(SupportConversation.id == created["conv"]))
                db.execute(delete(User).where(User.id == created["u"]))
                db.commit()
        engine.dispose()
