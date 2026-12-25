"""REAL PostgreSQL + Memurai/Redis end-to-end dispatch integration tests (Task 3: Scenarios A–F).

All tests use unique identifiers, isolated Redis stream keys, and clean up ONLY the
rows/keys they create — never flushing the user's normal Redis DB.
"""

import uuid
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import create_engine, delete, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config.settings import Settings, get_settings
from app.core.security import create_access_token, hash_password
from app.database.redis import get_redis
from app.database.session import get_db
from app.main import create_app
from app.models import (
    AccountStatus,
    DispatchOffer,
    DispatchOfferStatus,
    DispatchOutboxEvent,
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
from app.services.dispatch_outbox_service import publish_pending_outbox_events
from app.services.dispatch_queue_service import ack_job, publish_dispatch_job, read_new_jobs
from app.services.dispatch_service import expire_overdue_offers, process_dispatch_job
from app.services.rider_location_service import RIDER_GEO_KEY, RIDER_LAST_SEEN_KEY, _meta_key
from app.workers.dispatch_worker import run_dispatch_worker_cycle


def _require_live_infra() -> tuple[Settings, sessionmaker[Session], any, Redis]:
    base = get_settings()
    if not base.database_url.startswith("postgresql"):
        pytest.skip("DATABASE_URL is not PostgreSQL; skipping live E2E dispatch test.")
    pg_engine = create_engine(base.database_url, pool_pre_ping=True, connect_args={"connect_timeout": 2})
    try:
        with pg_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        pg_engine.dispose()
        pytest.skip(f"Live PostgreSQL unavailable: {type(exc).__name__}")

    try:
        redis = Redis.from_url(base.redis_url, decode_responses=True, socket_connect_timeout=1.5, socket_timeout=1.5)
        redis.ping()
    except Exception as exc:
        pg_engine.dispose()
        pytest.skip(f"Live Redis/Memurai unavailable: {type(exc).__name__}")

    return base, sessionmaker(bind=pg_engine, expire_on_commit=False, class_=Session), pg_engine, redis


def _seed_geo(redis: Redis, rider_id: uuid.UUID, lat: float, lng: float, recorded_at: datetime) -> None:
    rid = str(rider_id)
    ts = recorded_at.timestamp()
    pipe = redis.pipeline(transaction=True)
    pipe.geoadd(RIDER_GEO_KEY, (lng, lat, rid))
    pipe.hset(RIDER_LAST_SEEN_KEY, rid, str(ts))
    pipe.hset(
        _meta_key(rid),
        mapping={
            "rider_id": rid,
            "lat": str(lat),
            "lng": str(lng),
            "recorded_at": recorded_at.isoformat(),
            "last_seen_ts": str(ts),
        },
    )
    pipe.expire(_meta_key(rid), 600)
    pipe.execute()


@pytest.fixture
def live_dispatch_env() -> Generator[dict, None, None]:
    base, pg_sf, pg_engine, redis = _require_live_infra()
    tag = uuid.uuid4().hex[:10]
    stream_key = f"dispatch:e2e:{tag}"
    group_name = f"group_e2e_{tag}"
    cfg = base.model_copy(
        update={
            "environment": "test",
            "dispatch_stream_key": stream_key,
            "dispatch_consumer_group": group_name,
            "dispatch_offer_expiry_seconds": 30,
            "dispatch_pending_idle_ms": 0,
            "dispatch_worker_block_ms": 100,
            "dispatch_outbox_base_backoff_seconds": 0.5,
        }
    )

    app = create_app(settings=cfg)

    def _override_db() -> Generator[Session, None, None]:
        db = pg_sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_redis] = lambda: redis

    created: dict[str, list[uuid.UUID]] = {
        "users": [],
        "restaurants": [],
        "riders": [],
        "orders": [],
        "outbox_event_ids": [],
    }
    now = datetime.now(timezone.utc)
    # Place restaurant at an isolated ocean coordinate so real riders never collide with E2E tests.
    base_lat = Decimal("0.500000")
    base_lng = Decimal("0.500000")

    with pg_sf() as db:
        customer = User(
            full_name="E2E Customer",
            email=f"e2e.cust.{tag}@example.com",
            phone_number="+919100000001",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        owner = User(
            full_name="E2E Owner",
            email=f"e2e.owner.{tag}@example.com",
            phone_number="+919100000002",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RESTAURANT,
            account_status=AccountStatus.ACTIVE,
        )
        r1_user = User(
            full_name="E2E Rider One",
            email=f"e2e.r1.{tag}@example.com",
            phone_number="+919100000011",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        r2_user = User(
            full_name="E2E Rider Two",
            email=f"e2e.r2.{tag}@example.com",
            phone_number="+919100000012",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        db.add_all([customer, owner, r1_user, r2_user])
        db.flush()
        created["users"].extend([customer.id, owner.id, r1_user.id, r2_user.id])

        restaurant = Restaurant(
            owner_user_id=owner.id,
            name=f"E2E Bistro {tag}",
            description="E2E test kitchen",
            address="1 E2E Plaza",
            latitude=base_lat,
            longitude=base_lng,
            operating_status=RestaurantOperatingStatus.OPEN,
        )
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
        db.add_all([restaurant, p1, p2])
        db.flush()
        created["restaurants"].append(restaurant.id)
        created["riders"].extend([p1.id, p2.id])

        order = Order(
            customer_user_id=customer.id,
            restaurant_id=restaurant.id,
            order_status=OrderStatus.PREPARING,
            subtotal=Decimal("200.00"),
            delivery_fee=Decimal("40.00"),
            total=Decimal("240.00"),
            delivery_address="2 E2E Lane",
            delivery_latitude=Decimal("0.510000"),
            delivery_longitude=Decimal("0.510000"),
            idempotency_key=f"e2e-order-{tag}",
        )
        db.add(order)
        db.flush()
        created["orders"].append(order.id)

        payment = Payment(
            order_id=order.id,
            payment_provider="sandbox",
            provider_transaction_id=f"tx_e2e_{tag}",
            amount=Decimal("240.00"),
            payment_status=PaymentStatus.SUCCESSFUL,
        )
        db.add(payment)
        db.commit()

        tokens = {
            "owner": create_access_token(owner.id, owner.role, cfg)[0],
            "r1": create_access_token(r1_user.id, r1_user.role, cfg)[0],
            "r2": create_access_token(r2_user.id, r2_user.role, cfg)[0],
        }
        ids = {
            "order": order.id,
            "r1_profile": p1.id,
            "r2_profile": p2.id,
            "restaurant": restaurant.id,
        }

    # Seed Rider 1 closer (~0.11km) and Rider 2 farther (~1.1km) in live Memurai GEO
    _seed_geo(redis, ids["r1_profile"], 0.5010, 0.5000, now)
    _seed_geo(redis, ids["r2_profile"], 0.5100, 0.5000, now)

    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield {
                "client": client,
                "tokens": tokens,
                "ids": ids,
                "sf": pg_sf,
                "redis": redis,
                "settings": cfg,
                "now": now,
                "stream_key": stream_key,
            }
    finally:
        # Clean up ONLY the isolated rows and Redis keys created by this test run.
        with pg_sf() as db:
            ev_ids = db.scalars(
                select(DispatchOutboxEvent.event_id).where(
                    DispatchOutboxEvent.aggregate_id.in_(created["orders"])
                )
            ).all()
            for eid in ev_ids:
                redis.delete(f"dispatch:processed_events:{eid}")
            db.execute(
                delete(DispatchOutboxEvent).where(
                    DispatchOutboxEvent.aggregate_id.in_(created["orders"])
                )
            )
            db.execute(delete(DispatchOffer).where(DispatchOffer.order_id.in_(created["orders"])))
            db.execute(delete(Payment).where(Payment.order_id.in_(created["orders"])))
            db.execute(delete(OrderStatusHistory).where(OrderStatusHistory.order_id.in_(created["orders"])))
            db.execute(delete(Order).where(Order.id.in_(created["orders"])))
            db.execute(delete(Restaurant).where(Restaurant.id.in_(created["restaurants"])))
            db.execute(delete(RiderProfile).where(RiderProfile.id.in_(created["riders"])))
            db.execute(delete(User).where(User.id.in_(created["users"])))
            db.commit()

        for rid in created["riders"]:
            redis.zrem(RIDER_GEO_KEY, str(rid))
            redis.hdel(RIDER_LAST_SEEN_KEY, str(rid))
            redis.delete(_meta_key(str(rid)))
        redis.delete(stream_key)
        redis.delete(f"{stream_key}:dlq")
        redis.close()
        pg_engine.dispose()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.integration
def test_e2e_a_normal_dispatch_postgres_and_memurai(live_dispatch_env: dict) -> None:
    """Test A: READY -> outbox -> Memurai stream -> worker -> nearest rider receives offer."""
    client, tokens, ids, sf, redis, cfg, now = (
        live_dispatch_env["client"],
        live_dispatch_env["tokens"],
        live_dispatch_env["ids"],
        live_dispatch_env["sf"],
        live_dispatch_env["redis"],
        live_dispatch_env["settings"],
        live_dispatch_env["now"],
    )

    resp = client.post(
        f"/api/orders/{ids['order']}/status",
        json={"status": "ready_for_pickup"},
        headers=_auth(tokens["owner"]),
    )
    assert resp.status_code == 200
    assert resp.json()["external_status"] == "READY"

    with sf() as db:
        outbox = db.scalars(
            select(DispatchOutboxEvent).where(
                DispatchOutboxEvent.aggregate_id == ids["order"],
                DispatchOutboxEvent.aggregate_type == "order",
            )
        ).one()
        assert outbox.status == OutboxEventStatus.PENDING

    summary = run_dispatch_worker_cycle(
        cfg,
        consumer_name="e2e-worker-a",
        session_factory=sf,
        redis_client=redis,
        now=now,
        block_ms=50,
    )
    assert summary["outbox_published_count"] == 1
    assert summary["processed_count"] == 1
    assert summary["outcomes"][0]["outcome"] == "offer_created"

    offers_r1 = client.get(f"/api/riders/{ids['r1_profile']}/offers", headers=_auth(tokens["r1"]))
    assert offers_r1.status_code == 200
    assert len(offers_r1.json()["offers"]) == 1
    assert offers_r1.json()["offers"][0]["order_id"] == str(ids["order"])


@pytest.mark.integration
def test_e2e_b_rider_rejection_moves_to_next_eligible_rider(live_dispatch_env: dict) -> None:
    """Test B: Rider 1 rejects -> outbox -> worker -> Rider 2 gets offer (never Rider 1 again)."""
    client, tokens, ids, sf, redis, cfg, now = (
        live_dispatch_env["client"],
        live_dispatch_env["tokens"],
        live_dispatch_env["ids"],
        live_dispatch_env["sf"],
        live_dispatch_env["redis"],
        live_dispatch_env["settings"],
        live_dispatch_env["now"],
    )

    assert client.post(f"/api/orders/{ids['order']}/status", json={"status": "ready_for_pickup"}, headers=_auth(tokens["owner"])).status_code == 200
    run_dispatch_worker_cycle(cfg, consumer_name="e2e-b1", session_factory=sf, redis_client=redis, now=now, block_ms=50)

    r1_offers = client.get(f"/api/riders/{ids['r1_profile']}/offers", headers=_auth(tokens["r1"])).json()["offers"]
    assert len(r1_offers) == 1
    offer1_id = r1_offers[0]["offer_id"]

    rej = client.post(f"/api/riders/{ids['r1_profile']}/offers/{offer1_id}/reject", headers=_auth(tokens["r1"]))
    assert rej.status_code == 200
    assert rej.json()["offer_status"] == "rejected"

    run_dispatch_worker_cycle(cfg, consumer_name="e2e-b2", session_factory=sf, redis_client=redis, now=now + timedelta(seconds=2), block_ms=50)
    r2_offers = client.get(f"/api/riders/{ids['r2_profile']}/offers", headers=_auth(tokens["r2"])).json()["offers"]
    assert len(r2_offers) == 1
    assert r2_offers[0]["offer_status"] == "pending"

    # Reject Rider 2 as well -> no eligible riders remain; Rider 1 must NOT be offered again
    client.post(f"/api/riders/{ids['r2_profile']}/offers/{r2_offers[0]['offer_id']}/reject", headers=_auth(tokens["r2"]))
    summary = run_dispatch_worker_cycle(cfg, consumer_name="e2e-b3", session_factory=sf, redis_client=redis, now=now + timedelta(seconds=4), block_ms=50)
    assert any(o["outcome"] == "no_eligible_rider" for o in summary["outcomes"])

    with sf() as db:
        offers = db.scalars(select(DispatchOffer).where(DispatchOffer.order_id == ids["order"])).all()
        assert len(offers) == 2


@pytest.mark.integration
def test_e2e_c_offer_expiration_moves_to_next_rider(live_dispatch_env: dict) -> None:
    """Test C: Injectable clock >30s -> expiry sweep -> outbox -> worker -> Rider 2 gets offer."""
    client, tokens, ids, sf, redis, cfg, now = (
        live_dispatch_env["client"],
        live_dispatch_env["tokens"],
        live_dispatch_env["ids"],
        live_dispatch_env["sf"],
        live_dispatch_env["redis"],
        live_dispatch_env["settings"],
        live_dispatch_env["now"],
    )
    # Keep GPS fresh at t+35s so Rider 2 is still online after the 30s expiry test clock advance
    _seed_geo(redis, ids["r1_profile"], 0.5010, 0.5000, now + timedelta(seconds=20))
    _seed_geo(redis, ids["r2_profile"], 0.5100, 0.5000, now + timedelta(seconds=20))

    assert client.post(f"/api/orders/{ids['order']}/status", json={"status": "ready_for_pickup"}, headers=_auth(tokens["owner"])).status_code == 200
    run_dispatch_worker_cycle(cfg, consumer_name="e2e-c1", session_factory=sf, redis_client=redis, now=now, block_ms=50)

    with sf() as db:
        offer1 = db.scalars(select(DispatchOffer).where(DispatchOffer.order_id == ids["order"])).one()
        assert offer1.rider_id == ids["r1_profile"]
        exp = expire_overdue_offers(db, redis, settings=cfg, now=now + timedelta(seconds=31))
        assert str(offer1.id) in exp["expired_offer_ids"]

    run_dispatch_worker_cycle(cfg, consumer_name="e2e-c2", session_factory=sf, redis_client=redis, now=now + timedelta(seconds=32), block_ms=50)
    with sf() as db:
        offers = db.scalars(
            select(DispatchOffer).where(DispatchOffer.order_id == ids["order"]).order_by(DispatchOffer.created_at.asc())
        ).all()
        assert len(offers) == 2
        assert offers[0].offer_status == DispatchOfferStatus.EXPIRED
        assert offers[1].rider_id == ids["r2_profile"]
        assert offers[1].offer_status == DispatchOfferStatus.PENDING


@pytest.mark.integration
def test_e2e_d_offer_acceptance_updates_all_records(live_dispatch_env: dict) -> None:
    """Test D: Authenticated acceptance updates offer, order, rider availability/count, and history."""
    client, tokens, ids, sf, redis, cfg, now = (
        live_dispatch_env["client"],
        live_dispatch_env["tokens"],
        live_dispatch_env["ids"],
        live_dispatch_env["sf"],
        live_dispatch_env["redis"],
        live_dispatch_env["settings"],
        live_dispatch_env["now"],
    )

    assert client.post(f"/api/orders/{ids['order']}/status", json={"status": "ready_for_pickup"}, headers=_auth(tokens["owner"])).status_code == 200
    run_dispatch_worker_cycle(cfg, consumer_name="e2e-d", session_factory=sf, redis_client=redis, now=now, block_ms=50)

    offer_id = client.get(f"/api/riders/{ids['r1_profile']}/offers", headers=_auth(tokens["r1"])).json()["offers"][0]["offer_id"]
    acc = client.post(f"/api/riders/{ids['r1_profile']}/offers/{offer_id}/accept", headers=_auth(tokens["r1"]))
    assert acc.status_code == 200
    assert acc.json()["offer_status"] == "accepted"
    assert acc.json()["order_status"] == "assigned"
    assert acc.json()["external_order_status"] == "READY"

    with sf() as db:
        offer = db.get(DispatchOffer, uuid.UUID(offer_id))
        order = db.get(Order, ids["order"])
        rider = db.get(RiderProfile, ids["r1_profile"])
        assert offer.offer_status == DispatchOfferStatus.ACCEPTED
        assert offer.accepted_at is not None
        assert order.assigned_rider_id == ids["r1_profile"]
        assert order.order_status == OrderStatus.ASSIGNED
        assert rider.availability_status == RiderAvailability.BUSY
        assert rider.current_active_order_count == 1
        hist = db.scalars(select(OrderStatusHistory).where(OrderStatusHistory.order_id == order.id)).all()
        assert any(h.previous_status == OrderStatus.READY_FOR_PICKUP and h.new_status == OrderStatus.ASSIGNED for h in hist)


@pytest.mark.integration
def test_e2e_e_duplicate_event_delivery_is_idempotent(live_dispatch_env: dict) -> None:
    """Test E: Publishing/processing the same event_id twice creates only one active offer."""
    client, tokens, ids, sf, redis, cfg, now = (
        live_dispatch_env["client"],
        live_dispatch_env["tokens"],
        live_dispatch_env["ids"],
        live_dispatch_env["sf"],
        live_dispatch_env["redis"],
        live_dispatch_env["settings"],
        live_dispatch_env["now"],
    )

    assert client.post(f"/api/orders/{ids['order']}/status", json={"status": "ready_for_pickup"}, headers=_auth(tokens["owner"])).status_code == 200
    with sf() as db:
        outbox = db.scalars(
            select(DispatchOutboxEvent).where(
                DispatchOutboxEvent.aggregate_id == ids["order"],
                DispatchOutboxEvent.aggregate_type == "order",
            )
        ).one()
        stable_event_id = outbox.event_id

    # Publish the exact same event_id twice onto live Memurai Stream
    publish_dispatch_job(redis, order_id=ids["order"], event_type="order_ready", event_id=stable_event_id, settings=cfg)
    publish_dispatch_job(redis, order_id=ids["order"], event_type="order_ready", event_id=stable_event_id, settings=cfg)

    msgs = read_new_jobs(redis, consumer_name="e2e-dup", settings=cfg, count=10, block_ms=50)
    assert len(msgs) == 2
    outcomes = []
    with sf() as db:
        for mid, fields in msgs:
            outcomes.append(process_dispatch_job(db, redis, job=fields, settings=cfg, now=now)["outcome"])
            ack_job(redis, mid, settings=cfg)

    assert outcomes == ["offer_created", "duplicate_event"]
    with sf() as db:
        offers = db.scalars(select(DispatchOffer).where(DispatchOffer.order_id == ids["order"])).all()
        assert len(offers) == 1


@pytest.mark.integration
def test_e2e_f_redis_outage_recovery_via_outbox(live_dispatch_env: dict) -> None:
    """Test F: Outbox persists during Redis outage, then publishes & dispatches after recovery."""
    client, tokens, ids, sf, redis, cfg, now = (
        live_dispatch_env["client"],
        live_dispatch_env["tokens"],
        live_dispatch_env["ids"],
        live_dispatch_env["sf"],
        live_dispatch_env["redis"],
        live_dispatch_env["settings"],
        live_dispatch_env["now"],
    )

    assert client.post(f"/api/orders/{ids['order']}/status", json={"status": "ready_for_pickup"}, headers=_auth(tokens["owner"])).status_code == 200

    with patch.object(redis, "xadd", side_effect=RedisConnectionError("simulated outage")):
        failed = publish_pending_outbox_events(sf, redis, settings=cfg, now=now)
    assert failed["failed_count"] == 1
    assert failed["published_count"] == 0

    with sf() as db:
        row = db.scalars(
            select(DispatchOutboxEvent).where(
                DispatchOutboxEvent.aggregate_id == ids["order"],
                DispatchOutboxEvent.aggregate_type == "order",
            )
        ).one()
        assert row.status == OutboxEventStatus.PENDING
        assert row.attempts == 1
        assert row.next_retry_at is not None

    # Restore Redis and advance past retry backoff -> worker publishes & creates offer
    _seed_geo(redis, ids["r1_profile"], 0.5010, 0.5000, now + timedelta(seconds=5))
    summary = run_dispatch_worker_cycle(
        cfg,
        consumer_name="e2e-f-recovery",
        session_factory=sf,
        redis_client=redis,
        now=now + timedelta(seconds=5),
        block_ms=50,
    )
    assert summary["outbox_published_count"] == 1
    assert summary["processed_count"] == 1

    with sf() as db:
        row = db.scalars(
            select(DispatchOutboxEvent).where(
                DispatchOutboxEvent.aggregate_id == ids["order"],
                DispatchOutboxEvent.aggregate_type == "order",
            )
        ).one()
        assert row.status == OutboxEventStatus.PUBLISHED
        offers = db.scalars(select(DispatchOffer).where(DispatchOffer.order_id == ids["order"])).all()
        assert len(offers) == 1
        assert offers[0].rider_id == ids["r1_profile"]
