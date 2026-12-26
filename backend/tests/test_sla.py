"""Comprehensive Part 14 tests: SLA deadline, risk levels, combined priority scoring, batching SLA guard, surge+SLA flags, admin APIs, and live PG."""

import json
import math
import uuid
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, event, text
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
from app.schemas.sla import SlaRiskLevel
from app.services.sla_service import (
    check_batch_sla_compatibility,
    classify_sla_risk,
    compute_combined_priority_score,
    compute_preparation_delay_minutes,
    compute_sla_deadline,
)
from app.services.surge_service import prioritize_dispatch_jobs


class _MinimalSlaRedis:
    def get(self, *args, **kwargs):
        return None

    def set(self, *args, **kwargs):
        return True

    def geosearch(self, *args, **kwargs):
        return []

    def hmget(self, *args, **kwargs):
        return []


@pytest.fixture
def sla_env(tmp_path: Path) -> Generator[dict, None, None]:
    db_file = tmp_path / "sla_test.db"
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
    redis = _MinimalSlaRedis()
    now = datetime.now(timezone.utc)

    settings = Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="test",
        DEBUG=False,
        DATABASE_URL=f"sqlite:///{db_file.as_posix()}",
        REDIS_URL="redis://localhost:6379/15",
        JWT_SECRET_KEY="part14-test-only-jwt-secret-key-with-sufficient-entropy",
        JWT_ALGORITHM="HS256",
        ACCESS_TOKEN_EXPIRE_MINUTES=30,
        CORS_ORIGINS="http://localhost:5173",
        SLA_PRIORITY_ENABLED=True,
        SLA_DEFAULT_PREPARATION_MINUTES=20,
        SLA_DEFAULT_DELIVERY_MINUTES=30,
        SLA_CRITICAL_THRESHOLD_MINUTES=5,
        SLA_HIGH_THRESHOLD_MINUTES=10,
        SLA_MEDIUM_THRESHOLD_MINUTES=20,
        SLA_MAX_PRIORITY_BOOST=5.0,
        SURGE_DISPATCH_ENABLED=True,
        SURGE_MIN_ORDERS=2,
        SURGE_MAX_WAIT_SECONDS=180,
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
        cust = User(full_name="SLA Private Cust", email="slac@example.com", phone_number="+916600000001", password_hash=hash_password("Pass1234!"), role=UserRole.CUSTOMER, account_status=AccountStatus.ACTIVE)
        own = User(full_name="SLA Own", email="slao@example.com", phone_number="+916600000002", password_hash=hash_password("Pass1234!"), role=UserRole.RESTAURANT, account_status=AccountStatus.ACTIVE)
        rid = User(full_name="SLA Rider", email="slar@example.com", phone_number="+916600000003", password_hash=hash_password("Pass1234!"), role=UserRole.RIDER, account_status=AccountStatus.ACTIVE)
        adm = User(full_name="SLA Admin", email="slaa@example.com", phone_number="+916600000004", password_hash=hash_password("Pass1234!"), role=UserRole.ADMIN, account_status=AccountStatus.ACTIVE)
        db.add_all([cust, own, rid, adm])
        db.flush()

        rest = Restaurant(owner_user_id=own.id, name="SLA Kitchen", address="Addr", latitude=Decimal("12.971600"), longitude=Decimal("77.594600"), operating_status=RestaurantOperatingStatus.OPEN)
        db.add(rest)
        db.flush()

        # Total default SLA = 20 + 30 = 50 min
        def _make_order(age_min: int, status: OrderStatus = OrderStatus.READY_FOR_PICKUP, paid: bool = True) -> Order:
            o = Order(
                customer_user_id=cust.id,
                restaurant_id=rest.id,
                order_status=status,
                delivery_address="SLA Private Street 99",
                delivery_latitude=Decimal("12.975000"),
                delivery_longitude=Decimal("77.598000"),
                subtotal=Decimal("100.00"),
                delivery_fee=Decimal("40.00"),
                total=Decimal("140.00"),
                idempotency_key=f"sla-{age_min}-{uuid.uuid4().hex}",
                created_at=now - timedelta(minutes=age_min),
                updated_at=now - timedelta(minutes=2),
            )
            db.add(o)
            db.flush()
            if paid:
                db.add(Payment(order_id=o.id, payment_provider="sandbox_local", provider_transaction_id=f"SLA_SECRET_TX_{uuid.uuid4().hex}", amount=Decimal("140.00"), payment_status=PaymentStatus.SUCCESSFUL))
            return o

        o_normal = _make_order(10)     # 40 min left -> NORMAL
        o_medium = _make_order(35)     # 15 min left -> MEDIUM
        o_high = _make_order(42)       # 8 min left  -> HIGH
        o_critical = _make_order(47)   # 3 min left  -> CRITICAL
        o_breached = _make_order(55)   # -5 min left -> BREACHED
        o_unpaid = _make_order(48, OrderStatus.PENDING, paid=False)
        o_delivered = _make_order(60, OrderStatus.DELIVERED, paid=True)
        db.commit()

        def _hdr(u: User) -> dict[str, str]:
            tok, _ = create_access_token(u.id, u.role, settings)
            return {"Authorization": f"Bearer {tok}"}

        yield {
            "client": TestClient(app),
            "sf": sf,
            "redis": redis,
            "settings": settings,
            "now": now,
            "headers": {"cust": _hdr(cust), "own": _hdr(own), "rid": _hdr(rid), "adm": _hdr(adm)},
            "orders": {
                "normal": o_normal,
                "medium": o_medium,
                "high": o_high,
                "critical": o_critical,
                "breached": o_breached,
                "unpaid": o_unpaid,
                "delivered": o_delivered,
            },
        }
    engine.dispose()


def test_sla_classifications_thresholds_missing_and_terminal(sla_env: dict) -> None:
    s: Settings = sla_env["settings"]
    now: datetime = sla_env["now"]
    o = sla_env["orders"]

    assert classify_sla_risk(o["normal"], settings=s, now=now)[0] == SlaRiskLevel.NORMAL
    assert classify_sla_risk(o["medium"], settings=s, now=now)[0] == SlaRiskLevel.MEDIUM
    assert classify_sla_risk(o["high"], settings=s, now=now)[0] == SlaRiskLevel.HIGH
    assert classify_sla_risk(o["critical"], settings=s, now=now)[0] == SlaRiskLevel.CRITICAL

    b_risk, b_dl, b_rem, b_over, _ = classify_sla_risk(o["breached"], settings=s, now=now)
    assert b_risk == SlaRiskLevel.BREACHED and b_dl is not None and b_rem < 0 and b_over > 0

    assert classify_sla_risk(o["delivered"], settings=s, now=now)[0] == SlaRiskLevel.NOT_APPLICABLE
    assert classify_sla_risk(None, settings=s, now=now)[0] == SlaRiskLevel.UNKNOWN

    # Missing timestamp must NOT fabricate a breach
    no_ts = Order(id=uuid.uuid4(), order_status=OrderStatus.READY_FOR_PICKUP)
    no_ts.created_at = None  # type: ignore[assignment]
    assert compute_sla_deadline(no_ts, s) is None
    assert classify_sla_risk(no_ts, settings=s, now=now)[0] == SlaRiskLevel.UNKNOWN


def test_combined_priority_scoring_aging_bounds_and_batch_compat(sla_env: dict) -> None:
    s: Settings = sla_env["settings"]
    now: datetime = sla_env["now"]
    o = sla_env["orders"]

    normal_sc = compute_combined_priority_score(sla_risk=SlaRiskLevel.NORMAL, wait_seconds=10, settings=s)
    crit_sc = compute_combined_priority_score(sla_risk=SlaRiskLevel.CRITICAL, wait_seconds=10, settings=s)
    breach_sc = compute_combined_priority_score(sla_risk=SlaRiskLevel.BREACHED, wait_seconds=10, settings=s)
    assert normal_sc < crit_sc < breach_sc

    # Non-finite inputs safely bounded
    safe_sc = compute_combined_priority_score(
        sla_risk=SlaRiskLevel.HIGH,
        wait_seconds=float("inf"),
        prep_delay_minutes=float("nan"),
        surge_multiplier=float("inf"),
        settings=s,
    )
    assert math.isfinite(safe_sc) and 0.0 <= safe_sc <= 25.0

    # Batch SLA guard rejects batches whose projected route breaches an order's deadline
    ok_batch, _ = check_batch_sla_compatibility([o["normal"]], estimated_route_minutes=10, settings=s, now=now)
    assert ok_batch is True
    bad_batch, reason = check_batch_sla_compatibility([o["critical"]], estimated_route_minutes=15, settings=s, now=now)
    assert bad_batch is False and "sla_violation_projected" in reason

    # When SLA disabled, batch compatibility check is a no-op
    sla_off = s.model_copy(update={"sla_priority_enabled": False})
    assert check_batch_sla_compatibility([o["critical"]], estimated_route_minutes=99, settings=sla_off, now=now)[0] is True


def test_all_four_feature_flag_combinations_for_dispatch_priority(sla_env: dict) -> None:
    sf, redis, s, now = sla_env["sf"], sla_env["redis"], sla_env["settings"], sla_env["now"]
    o = sla_env["orders"]
    jobs = [
        ("1-0", {"order_id": str(o["normal"].id)}),
        ("2-0", {"order_id": str(o["critical"].id)}),
    ]

    # 1. Both disabled -> preserves FIFO
    c00 = s.model_copy(update={"sla_priority_enabled": False, "surge_dispatch_enabled": False})
    assert prioritize_dispatch_jobs(jobs, session_factory=sf, redis=redis, settings=c00, now=now) == jobs

    # 2. SLA enabled, surge disabled -> CRITICAL comes first
    c10 = s.model_copy(update={"sla_priority_enabled": True, "surge_dispatch_enabled": False})
    res10 = prioritize_dispatch_jobs(jobs, session_factory=sf, redis=redis, settings=c10, now=now)
    assert res10[0][1]["order_id"] == str(o["critical"].id)

    # 3. SLA disabled, surge enabled -> runs without error
    c01 = s.model_copy(update={"sla_priority_enabled": False, "surge_dispatch_enabled": True})
    res01 = prioritize_dispatch_jobs(jobs, session_factory=sf, redis=redis, settings=c01, now=now)
    assert len(res01) == 2

    # 4. Both enabled -> CRITICAL comes first with combined bounded score
    res11 = prioritize_dispatch_jobs(jobs, session_factory=sf, redis=redis, settings=s, now=now)
    assert res11[0][1]["order_id"] == str(o["critical"].id)


def test_admin_sla_apis_rbac_pagination_and_no_pii(sla_env: dict) -> None:
    c: TestClient = sla_env["client"]
    h = sla_env["headers"]
    o = sla_env["orders"]

    # Auth matrix
    assert c.get("/api/admin/dispatch/sla-metrics").status_code == 401
    assert c.get("/api/admin/dispatch/sla-metrics", headers=h["cust"]).status_code == 403
    assert c.get("/api/admin/dispatch/sla-orders", headers=h["own"]).status_code == 403
    assert c.get("/api/admin/dispatch/sla-orders", headers=h["rid"]).status_code == 403

    # Metrics exclude unpaid pending & delivered orders
    r_met = c.get("/api/admin/dispatch/sla-metrics", headers=h["adm"])
    assert r_met.status_code == 200
    body = r_met.json()
    assert body["eligible_order_count"] == 5
    assert body["at_risk_count"] == 3  # HIGH + CRITICAL + BREACHED
    assert body["risk_counts"]["BREACHED"] == 1
    assert body["risk_counts"]["CRITICAL"] == 1
    assert body["risk_counts"]["HIGH"] == 1

    # No customer PII, private addresses, or payment secrets leaked
    raw = json.dumps(body)
    for forbidden in ("slac@example.com", "SLA Private Cust", "+916600000001", "SLA Private Street 99", "SLA_SECRET_TX"):
        assert forbidden not in raw

    # Pagination
    r_p1 = c.get("/api/admin/dispatch/sla-orders?page=1&page_size=2", headers=h["adm"])
    assert r_p1.status_code == 200
    assert len(r_p1.json()["items"]) == 2
    assert r_p1.json()["total"] == 5
    assert r_p1.json()["total_pages"] == 3
    # Highest risk order comes first
    assert r_p1.json()["items"][0]["sla_risk_level"] == "BREACHED"

    # Single order detail + 404
    r_det = c.get(f"/api/admin/dispatch/sla-orders/{o['critical'].id}", headers=h["adm"])
    assert r_det.status_code == 200
    assert r_det.json()["sla_risk_level"] == "CRITICAL"
    assert c.get(f"/api/admin/dispatch/sla-orders/{uuid.uuid4()}", headers=h["adm"]).status_code == 404


@pytest.mark.integration
def test_live_pg_sla_calculation_no_price_mutation() -> None:
    """Verify SLA evaluation reads real PostgreSQL UTC timestamps without modifying pricing."""
    base = get_settings()
    if not base.database_url.startswith("postgresql"):
        pytest.skip("DATABASE_URL is not PostgreSQL; skipping live Part 14 PG test.")

    engine = create_engine(base.database_url, pool_pre_ping=True, connect_args={"connect_timeout": 2})
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        engine.dispose()
        pytest.skip(f"Live PostgreSQL unavailable: {type(exc).__name__}")

    sf = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    created: dict[str, uuid.UUID] = {}
    cfg = base.model_copy(update={"sla_priority_enabled": True})
    try:
        suf = uuid.uuid4().hex[:8]
        with sf() as db:
            u = User(full_name="P14 C", email=f"p14c-{suf}@example.com", phone_number=f"+912{suf[:7]}01", password_hash=hash_password("Pass1234!"), role=UserRole.CUSTOMER, account_status=AccountStatus.ACTIVE)
            ow = User(full_name="P14 O", email=f"p14o-{suf}@example.com", phone_number=f"+912{suf[:7]}02", password_hash=hash_password("Pass1234!"), role=UserRole.RESTAURANT, account_status=AccountStatus.ACTIVE)
            db.add_all([u, ow])
            db.flush()
            rest = Restaurant(owner_user_id=ow.id, name=f"P14 Rest {suf}", address="Indiranagar", latitude=Decimal("12.971600"), longitude=Decimal("77.594600"), operating_status=RestaurantOperatingStatus.OPEN)
            db.add(rest)
            db.flush()
            o = Order(
                customer_user_id=u.id,
                restaurant_id=rest.id,
                order_status=OrderStatus.READY_FOR_PICKUP,
                delivery_address="SLA Live",
                delivery_latitude=Decimal("12.975000"),
                delivery_longitude=Decimal("77.598000"),
                subtotal=Decimal("100.00"),
                delivery_fee=Decimal("40.00"),
                total=Decimal("140.00"),
                idempotency_key=f"p14-{suf}",
                created_at=datetime.now(timezone.utc) - timedelta(minutes=47),
            )
            db.add(o)
            db.commit()
            created = {"u": u.id, "ow": ow.id, "rest": rest.id, "o": o.id}

            risk, dl, rem, _, _ = classify_sla_risk(o, settings=cfg)
            assert risk == SlaRiskLevel.CRITICAL
            assert dl is not None and rem is not None
            assert o.total == Decimal("140.00")
    finally:
        if created:
            with sf() as db:
                db.execute(delete(Order).where(Order.id == created["o"]))
                db.execute(delete(Restaurant).where(Restaurant.id == created["rest"]))
                db.execute(delete(User).where(User.id.in_([created["u"], created["ow"]])))
                db.commit()
        engine.dispose()
