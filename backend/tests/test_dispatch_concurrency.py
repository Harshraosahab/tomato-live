"""Part 8 REAL PostgreSQL concurrency integration tests (Scenarios A–J) & invariant checkers.

Every test executes genuinely overlapping operations using `ThreadPoolExecutor` +
`threading.Barrier` with separate SQLAlchemy sessions connected to real PostgreSQL
(and real Memurai/Redis with isolated stream keys where required). Never claims
PostgreSQL concurrency safety via SQLite.
"""

import threading
import uuid
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import pytest
from redis import Redis
from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config.settings import Settings, get_settings
from app.core.exceptions import ConflictError
from app.core.security import hash_password
from app.models import (
    AccountStatus,
    DispatchOffer,
    DispatchOfferStatus,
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
from app.services.dispatch_queue_service import (
    ack_job,
    publish_dispatch_job,
    read_new_jobs,
    reclaim_pending_jobs,
)
from app.services.dispatch_service import (
    accept_rider_offer,
    expire_overdue_offers,
    process_dispatch_job,
    reject_rider_offer,
)
from app.services.order_service import transition_order_status
from app.services.rider_location_service import RIDER_GEO_KEY, RIDER_LAST_SEEN_KEY, _meta_key

ACTIVE_ORDER_STATUSES = (
    OrderStatus.ASSIGNED,
    OrderStatus.PICKED_UP,
    OrderStatus.IN_TRANSIT,
)


def _require_pg_and_redis() -> tuple[Settings, sessionmaker[Session], any, Redis]:
    base = get_settings()
    if not base.database_url.startswith("postgresql"):
        pytest.skip("DATABASE_URL is not PostgreSQL; skipping Part 8 concurrency test.")
    engine = create_engine(
        base.database_url,
        pool_size=12,
        max_overflow=12,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 2},
    )
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        engine.dispose()
        pytest.skip(f"Live PostgreSQL unavailable: {type(exc).__name__}")

    try:
        redis = Redis.from_url(
            base.redis_url,
            decode_responses=True,
            socket_connect_timeout=1.5,
            socket_timeout=1.5,
        )
        redis.ping()
    except Exception as exc:
        engine.dispose()
        pytest.skip(f"Live Redis/Memurai unavailable: {type(exc).__name__}")

    return (
        base,
        sessionmaker(bind=engine, expire_on_commit=False, class_=Session),
        engine,
        redis,
    )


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


def assert_dispatch_invariants(
    db: Session,
    *,
    order_ids: list[uuid.UUID],
    rider_ids: list[uuid.UUID],
) -> None:
    """Reusable Task 10 invariant checker across all scoped test orders and riders."""
    for oid in order_ids:
        order = db.get(Order, oid)
        assert order is not None

        offers = db.scalars(select(DispatchOffer).where(DispatchOffer.order_id == oid)).all()
        pending_offers = [o for o in offers if o.offer_status == DispatchOfferStatus.PENDING]
        accepted_offers = [o for o in offers if o.offer_status == DispatchOfferStatus.ACCEPTED]

        # Invariant 7: at most one active pending offer per order
        assert len(pending_offers) <= 1, f"Order {oid} has {len(pending_offers)} pending offers"
        # Invariant 1: at most one accepted offer per order
        assert len(accepted_offers) <= 1, f"Order {oid} has {len(accepted_offers)} accepted offers"

        # Invariant 4: accepted offer belongs to order's assigned rider
        if accepted_offers:
            assert order.assigned_rider_id == accepted_offers[0].rider_id

        # Invariant 6: cancelled order cannot be assigned or have pending/accepted offers
        if order.order_status == OrderStatus.CANCELLED:
            assert order.assigned_rider_id is None
            assert len(pending_offers) == 0
            assert len(accepted_offers) == 0

        # Invariants 8 & 9: at most one pickup and one delivery history transition per order
        history = db.scalars(
            select(OrderStatusHistory).where(OrderStatusHistory.order_id == oid)
        ).all()
        pickup_hist = [h for h in history if h.new_status == OrderStatus.PICKED_UP]
        delivered_hist = [h for h in history if h.new_status == OrderStatus.DELIVERED]
        assert len(pickup_hist) <= 1, f"Order {oid} has duplicate PICKED_UP history"
        assert len(delivered_hist) <= 1, f"Order {oid} has duplicate DELIVERED history"

    for rid in rider_ids:
        rider = db.get(RiderProfile, rid)
        assert rider is not None
        # Invariant 2: rider never exceeds max_order_capacity
        assert 0 <= rider.current_active_order_count <= rider.max_order_capacity, (
            f"Rider {rid} count {rider.current_active_order_count} out of range [0, {rider.max_order_capacity}]"
        )
        # Invariant 3: active count matches actual active order assignments
        actual_active = db.scalar(
            select(func.count(Order.id)).where(
                Order.assigned_rider_id == rid,
                Order.order_status.in_(ACTIVE_ORDER_STATUSES),
            )
        )
        assert rider.current_active_order_count == actual_active, (
            f"Rider {rid} active count {rider.current_active_order_count} != actual {actual_active}"
        )


@pytest.fixture
def pg_conc_env() -> Generator[dict, None, None]:
    base, pg_sf, pg_engine, redis = _require_pg_and_redis()
    tag = uuid.uuid4().hex[:10]
    stream_key = f"dispatch:conc:{tag}"
    group_name = f"group_conc_{tag}"
    cfg = base.model_copy(
        update={
            "environment": "test",
            "dispatch_stream_key": stream_key,
            "dispatch_consumer_group": group_name,
            "dispatch_offer_expiry_seconds": 30,
            "dispatch_pending_idle_ms": 0,
            "dispatch_worker_block_ms": 100,
        }
    )

    created = {
        "users": [],
        "restaurants": [],
        "riders": [],
        "orders": [],
    }

    def _make_actors(
        *,
        num_riders: int = 1,
        rider_capacity: int = 1,
        num_orders: int = 1,
    ) -> dict:
        with pg_sf() as db:
            cust = User(
                full_name="Conc Customer",
                email=f"conc.cust.{uuid.uuid4().hex[:8]}@example.com",
                phone_number="+919300000001",
                password_hash=hash_password("Pass1234!"),
                role=UserRole.CUSTOMER,
                account_status=AccountStatus.ACTIVE,
            )
            owner = User(
                full_name="Conc Owner",
                email=f"conc.owner.{uuid.uuid4().hex[:8]}@example.com",
                phone_number="+919300000002",
                password_hash=hash_password("Pass1234!"),
                role=UserRole.RESTAURANT,
                account_status=AccountStatus.ACTIVE,
            )
            db.add_all([cust, owner])
            db.flush()
            created["users"].extend([cust.id, owner.id])

            rest = Restaurant(
                owner_user_id=owner.id,
                name=f"Conc Kitchen {tag}",
                description="PG concurrency kitchen",
                address="1 Concurrency Way",
                latitude=Decimal("0.750000"),
                longitude=Decimal("0.750000"),
                operating_status=RestaurantOperatingStatus.OPEN,
            )
            db.add(rest)
            db.flush()
            created["restaurants"].append(rest.id)

            rider_profiles = []
            for i in range(num_riders):
                ru = User(
                    full_name=f"Conc Rider {i}",
                    email=f"conc.r{i}.{uuid.uuid4().hex[:8]}@example.com",
                    phone_number=f"+9193000001{i:02d}",
                    password_hash=hash_password("Pass1234!"),
                    role=UserRole.RIDER,
                    account_status=AccountStatus.ACTIVE,
                )
                db.add(ru)
                db.flush()
                created["users"].append(ru.id)
                rp = RiderProfile(
                    user_id=ru.id,
                    vehicle_type=VehicleType.SCOOTER,
                    availability_status=RiderAvailability.AVAILABLE,
                    max_order_capacity=rider_capacity,
                    current_active_order_count=0,
                )
                db.add(rp)
                db.flush()
                created["riders"].append(rp.id)
                rider_profiles.append(rp)

            orders = []
            for j in range(num_orders):
                o = Order(
                    customer_user_id=cust.id,
                    restaurant_id=rest.id,
                    order_status=OrderStatus.READY_FOR_PICKUP,
                    subtotal=Decimal("100.00"),
                    delivery_fee=Decimal("40.00"),
                    total=Decimal("140.00"),
                    delivery_address=f"{j} Test St",
                    delivery_latitude=Decimal("0.760000"),
                    delivery_longitude=Decimal("0.760000"),
                    idempotency_key=f"conc-o-{uuid.uuid4().hex[:12]}",
                )
                db.add(o)
                db.flush()
                created["orders"].append(o.id)
                db.add(
                    Payment(
                        order_id=o.id,
                        payment_provider="sandbox",
                        provider_transaction_id=f"tx_{o.id}",
                        amount=Decimal("140.00"),
                        payment_status=PaymentStatus.SUCCESSFUL,
                    )
                )
                orders.append(o)

            db.commit()
            return {
                "owner": owner,
                "customer": cust,
                "restaurant": rest,
                "riders": rider_profiles,
                "orders": orders,
            }

    def _make_offer(order_id: uuid.UUID, rider_id: uuid.UUID, *, created_at: datetime, expires_seconds: int = 30) -> DispatchOffer:
        with pg_sf() as db:
            offer = DispatchOffer(
                order_id=order_id,
                rider_id=rider_id,
                offer_status=DispatchOfferStatus.PENDING,
                created_at=created_at,
                expires_at=created_at + timedelta(seconds=expires_seconds),
                accepted_at=None,
            )
            db.add(offer)
            db.commit()
            db.refresh(offer)
            return offer

    try:
        yield {
            "sf": pg_sf,
            "redis": redis,
            "cfg": cfg,
            "make_actors": _make_actors,
            "make_offer": _make_offer,
            "created": created,
            "stream_key": stream_key,
        }
    finally:
        with pg_sf() as db:
            if created["orders"]:
                eids = db.scalars(
                    select(DispatchOutboxEvent.event_id).where(
                        DispatchOutboxEvent.aggregate_id.in_(created["orders"])
                    )
                ).all()
                for eid in eids:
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
            if created["restaurants"]:
                db.execute(delete(Restaurant).where(Restaurant.id.in_(created["restaurants"])))
            if created["riders"]:
                db.execute(delete(RiderProfile).where(RiderProfile.id.in_(created["riders"])))
            if created["users"]:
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


@pytest.mark.integration
def test_a_simultaneous_offer_acceptance(pg_conc_env: dict) -> None:
    """Test A: Two concurrent acceptance attempts on the same offer -> 1 wins, 1 gets 409."""
    sf, now = pg_conc_env["sf"], datetime.now(timezone.utc)
    data = pg_conc_env["make_actors"](num_riders=1, rider_capacity=1, num_orders=1)
    rider, order = data["riders"][0], data["orders"][0]
    offer = pg_conc_env["make_offer"](order.id, rider.id, created_at=now)

    barrier = threading.Barrier(2)

    def _try_accept(_i: int) -> str:
        with sf() as db:
            rp = db.get(RiderProfile, rider.id)
            barrier.wait(timeout=5)
            try:
                accept_rider_offer(db, rider_profile=rp, offer_id=offer.id, now=now + timedelta(seconds=1))
                return "accepted"
            except ConflictError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_try_accept, range(2)))

    assert sorted(results) == ["accepted", "conflict"]
    with sf() as db:
        assert_dispatch_invariants(db, order_ids=[order.id], rider_ids=[rider.id])
        assert db.get(RiderProfile, rider.id).current_active_order_count == 1
        hist = db.scalars(select(OrderStatusHistory).where(OrderStatusHistory.order_id == order.id)).all()
        assert len(hist) == 1


@pytest.mark.integration
def test_b_rider_capacity_1_protection(pg_conc_env: dict) -> None:
    """Test B: Capacity-1 rider targeted by 2 concurrent orders -> only 1 assignment succeeds."""
    sf, now = pg_conc_env["sf"], datetime.now(timezone.utc)
    data = pg_conc_env["make_actors"](num_riders=1, rider_capacity=1, num_orders=2)
    rider = data["riders"][0]
    o1, o2 = data["orders"]
    off1 = pg_conc_env["make_offer"](o1.id, rider.id, created_at=now)
    off2 = pg_conc_env["make_offer"](o2.id, rider.id, created_at=now)

    barrier = threading.Barrier(2)

    def _try_accept(offer_id: uuid.UUID) -> str:
        with sf() as db:
            rp = db.get(RiderProfile, rider.id)
            barrier.wait(timeout=5)
            try:
                accept_rider_offer(db, rider_profile=rp, offer_id=offer_id, now=now + timedelta(seconds=1))
                return "accepted"
            except ConflictError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_try_accept, [off1.id, off2.id]))

    assert sorted(results) == ["accepted", "conflict"]
    with sf() as db:
        assert_dispatch_invariants(db, order_ids=[o1.id, o2.id], rider_ids=[rider.id])
        assert db.get(RiderProfile, rider.id).current_active_order_count == 1
        assert db.get(RiderProfile, rider.id).availability_status == RiderAvailability.BUSY


@pytest.mark.integration
def test_c_rider_capacity_2_allows_two_and_rejects_third(pg_conc_env: dict) -> None:
    """Test C: Capacity-2 rider accepts 2 concurrent orders (count=2, BUSY); 3rd rejected."""
    sf, now = pg_conc_env["sf"], datetime.now(timezone.utc)
    data = pg_conc_env["make_actors"](num_riders=1, rider_capacity=2, num_orders=3)
    rider = data["riders"][0]
    o1, o2, o3 = data["orders"]
    off1 = pg_conc_env["make_offer"](o1.id, rider.id, created_at=now)
    off2 = pg_conc_env["make_offer"](o2.id, rider.id, created_at=now)
    off3 = pg_conc_env["make_offer"](o3.id, rider.id, created_at=now)

    barrier = threading.Barrier(2)

    def _accept(offer_id: uuid.UUID) -> str:
        with sf() as db:
            rp = db.get(RiderProfile, rider.id)
            barrier.wait(timeout=5)
            try:
                accept_rider_offer(db, rider_profile=rp, offer_id=offer_id, now=now + timedelta(seconds=1))
                return "accepted"
            except ConflictError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        res_pair = list(pool.map(_accept, [off1.id, off2.id]))

    assert res_pair == ["accepted", "accepted"]
    with sf() as db:
        rp = db.get(RiderProfile, rider.id)
        assert rp.current_active_order_count == 2
        assert rp.availability_status == RiderAvailability.BUSY
        with pytest.raises(ConflictError):
            accept_rider_offer(db, rider_profile=rp, offer_id=off3.id, now=now + timedelta(seconds=2))
        assert_dispatch_invariants(db, order_ids=[o1.id, o2.id, o3.id], rider_ids=[rider.id])


@pytest.mark.integration
def test_d_acceptance_versus_expiry_race(pg_conc_env: dict) -> None:
    """Test D: Concurrent acceptance vs expiration -> strictly one wins, never both."""
    sf, cfg = pg_conc_env["sf"], pg_conc_env["cfg"]
    t0 = datetime(2026, 12, 25, 18, 0, 0, tzinfo=timezone.utc)
    data = pg_conc_env["make_actors"](num_riders=1, rider_capacity=1, num_orders=1)
    rider, order = data["riders"][0], data["orders"][0]
    offer = pg_conc_env["make_offer"](order.id, rider.id, created_at=t0, expires_seconds=30)

    barrier = threading.Barrier(2)

    def _accept() -> str:
        with sf() as db:
            rp = db.get(RiderProfile, rider.id)
            barrier.wait(timeout=5)
            try:
                # 1ms before expiry boundary
                accept_rider_offer(db, rider_profile=rp, offer_id=offer.id, now=t0 + timedelta(seconds=29, milliseconds=999))
                return "accepted"
            except ConflictError:
                return "conflict"

    def _expire() -> str:
        with sf() as db:
            barrier.wait(timeout=5)
            # 1ms past expiry boundary
            res = expire_overdue_offers(db, None, settings=cfg, now=t0 + timedelta(seconds=30, milliseconds=1))
            return "expired" if str(offer.id) in res["expired_offer_ids"] else "skipped"

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_acc = pool.submit(_accept)
        f_exp = pool.submit(_expire)
        acc_res, exp_res = f_acc.result(), f_exp.result()

    assert (acc_res, exp_res) in (("accepted", "skipped"), ("conflict", "expired"))
    with sf() as db:
        assert_dispatch_invariants(db, order_ids=[order.id], rider_ids=[rider.id])
        outbox_exp = db.scalars(
            select(DispatchOutboxEvent).where(
                DispatchOutboxEvent.aggregate_id == order.id,
                DispatchOutboxEvent.event_type == "offer_expired",
            )
        ).all()
        if exp_res == "expired":
            assert len(outbox_exp) == 1
        else:
            assert len(outbox_exp) == 0


@pytest.mark.integration
def test_e_duplicate_concurrent_rejection_single_outbox_event(pg_conc_env: dict) -> None:
    """Test E: Two concurrent rejections of the same offer -> 1 wins, exactly 1 outbox event."""
    sf, cfg, now = pg_conc_env["sf"], pg_conc_env["cfg"], datetime.now(timezone.utc)
    data = pg_conc_env["make_actors"](num_riders=1, rider_capacity=1, num_orders=1)
    rider, order = data["riders"][0], data["orders"][0]
    offer = pg_conc_env["make_offer"](order.id, rider.id, created_at=now)

    barrier = threading.Barrier(2)

    def _reject(_i: int) -> str:
        with sf() as db:
            rp = db.get(RiderProfile, rider.id)
            barrier.wait(timeout=5)
            try:
                reject_rider_offer(db, None, rider_profile=rp, offer_id=offer.id, settings=cfg, now=now + timedelta(seconds=1))
                return "rejected"
            except ConflictError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_reject, range(2)))

    assert sorted(results) == ["conflict", "rejected"]
    with sf() as db:
        outbox_rej = db.scalars(
            select(DispatchOutboxEvent).where(
                DispatchOutboxEvent.aggregate_id == order.id,
                DispatchOutboxEvent.event_type == "offer_rejected",
            )
        ).all()
        assert len(outbox_rej) == 1
        assert_dispatch_invariants(db, order_ids=[order.id], rider_ids=[rider.id])


@pytest.mark.integration
def test_f_duplicate_concurrent_worker_processing_no_redis_dedup(pg_conc_env: dict) -> None:
    """Test F: 3 workers process the same event concurrently with NO Redis dedup -> 1 pending offer."""
    sf, redis, cfg, now = pg_conc_env["sf"], pg_conc_env["redis"], pg_conc_env["cfg"], datetime.now(timezone.utc)
    data = pg_conc_env["make_actors"](num_riders=2, rider_capacity=1, num_orders=1)
    r1, r2 = data["riders"]
    order = data["orders"][0]
    _seed_geo(redis, r1.id, 0.7510, 0.7500, now)
    _seed_geo(redis, r2.id, 0.7520, 0.7500, now)

    barrier = threading.Barrier(3)
    job = {"order_id": str(order.id), "event_id": f"evt-no-dedup-{uuid.uuid4().hex[:8]}"}

    def _run_worker(_i: int) -> str:
        with sf() as db:
            barrier.wait(timeout=5)
            return process_dispatch_job(db, redis, job=job, settings=cfg, now=now)["outcome"]

    # Force Redis dedup miss OUTSIDE worker threads (unittest.mock.patch is not thread-safe)
    # so PostgreSQL locks + partial unique index prove correctness!
    with patch("app.services.dispatch_service._is_event_processed", return_value=False):
        with ThreadPoolExecutor(max_workers=3) as pool:
            outcomes = list(pool.map(_run_worker, range(3)))

    assert outcomes.count("offer_created") == 1
    assert outcomes.count("offer_already_pending") == 2
    with sf() as db:
        assert_dispatch_invariants(db, order_ids=[order.id], rider_ids=[r1.id, r2.id])


@pytest.mark.integration
def test_g_cancellation_versus_offer_acceptance(pg_conc_env: dict) -> None:
    """Test G: Race order cancellation vs offer acceptance -> cancelled order is NEVER assigned."""
    sf, now = pg_conc_env["sf"], datetime.now(timezone.utc)
    data = pg_conc_env["make_actors"](num_riders=1, rider_capacity=1, num_orders=1)
    rider, owner, order = data["riders"][0], data["owner"], data["orders"][0]
    offer = pg_conc_env["make_offer"](order.id, rider.id, created_at=now)

    barrier = threading.Barrier(2)

    def _accept() -> str:
        with sf() as db:
            rp = db.get(RiderProfile, rider.id)
            barrier.wait(timeout=5)
            try:
                accept_rider_offer(db, rider_profile=rp, offer_id=offer.id, now=now + timedelta(seconds=1))
                return "accepted"
            except ConflictError:
                return "conflict"

    def _cancel() -> str:
        with sf() as db:
            actor = db.get(User, owner.id)
            barrier.wait(timeout=5)
            try:
                transition_order_status(db, order_id=order.id, target_status=OrderStatus.CANCELLED, actor=actor)
                return "cancelled"
            except ConflictError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_acc = pool.submit(_accept)
        f_can = pool.submit(_cancel)
        acc_res, can_res = f_acc.result(), f_can.result()

    assert (acc_res, can_res) in (("accepted", "conflict"), ("conflict", "cancelled"))
    with sf() as db:
        assert_dispatch_invariants(db, order_ids=[order.id], rider_ids=[rider.id])


@pytest.mark.integration
def test_h_concurrent_delivery_capacity_release_once(pg_conc_env: dict) -> None:
    """Test H: Two concurrent delivery calls -> capacity decremented once, 1 delivery history row."""
    sf = pg_conc_env["sf"]
    data = pg_conc_env["make_actors"](num_riders=1, rider_capacity=1, num_orders=1)
    rider, order = data["riders"][0], data["orders"][0]

    with sf() as db:
        o = db.get(Order, order.id)
        rp = db.get(RiderProfile, rider.id)
        o.order_status = OrderStatus.PICKED_UP
        o.assigned_rider_id = rp.id
        rp.availability_status = RiderAvailability.BUSY
        rp.current_active_order_count = 1
        db.commit()

    barrier = threading.Barrier(2)

    def _deliver(_i: int) -> str:
        with sf() as db:
            ru = db.get(User, rider.user_id)
            barrier.wait(timeout=5)
            try:
                transition_order_status(db, order_id=order.id, target_status=OrderStatus.DELIVERED, actor=ru)
                return "delivered"
            except ConflictError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_deliver, range(2)))

    assert sorted(results) == ["conflict", "delivered"]
    with sf() as db:
        assert_dispatch_invariants(db, order_ids=[order.id], rider_ids=[rider.id])
        rp = db.get(RiderProfile, rider.id)
        assert rp.current_active_order_count == 0
        assert rp.availability_status == RiderAvailability.AVAILABLE


@pytest.mark.integration
def test_i_worker_failure_recovery_no_duplicate_offer(pg_conc_env: dict) -> None:
    """Test I: Worker reads job & crashes before ACK; recovered job creates exactly one offer."""
    sf, redis, cfg, now = pg_conc_env["sf"], pg_conc_env["redis"], pg_conc_env["cfg"], datetime.now(timezone.utc)
    data = pg_conc_env["make_actors"](num_riders=1, rider_capacity=1, num_orders=1)
    rider, order = data["riders"][0], data["orders"][0]
    _seed_geo(redis, rider.id, 0.7510, 0.7500, now)

    publish_dispatch_job(redis, order_id=order.id, event_type="order_ready", settings=cfg)
    msgs = read_new_jobs(redis, consumer_name="crashed-w1", settings=cfg, block_ms=50)
    assert len(msgs) == 1

    # Simulate partial crash: DB offer committed by w1, ACK never sent
    with sf() as db:
        first_res = process_dispatch_job(db, redis, job=msgs[0][1], settings=cfg, now=now)
    assert first_res["outcome"] == "offer_created"

    # Worker w2 reclaims unacknowledged message (even after dedup key deleted) and processes safely
    redis.delete(f"dispatch:processed_events:{msgs[0][1]['event_id']}")
    reclaimed = reclaim_pending_jobs(redis, consumer_name="recovered-w2", settings=cfg, min_idle_ms=0)
    assert len(reclaimed) == 1
    with sf() as db:
        second_res = process_dispatch_job(db, redis, job=reclaimed[0][1], settings=cfg, now=now + timedelta(seconds=1))
    assert second_res["outcome"] == "offer_already_pending"
    ack_job(redis, reclaimed[0][0], settings=cfg)

    with sf() as db:
        assert_dispatch_invariants(db, order_ids=[order.id], rider_ids=[rider.id])


@pytest.mark.integration
def test_j_repeated_concurrency_stress_invariants(pg_conc_env: dict) -> None:
    """Test J: Repeated rounds of concurrent acceptance & assignment preserve all invariants."""
    sf, now = pg_conc_env["sf"], datetime.now(timezone.utc)
    rounds = 5
    data = pg_conc_env["make_actors"](num_riders=1, rider_capacity=1, num_orders=rounds)
    rider = data["riders"][0]
    orders = data["orders"]

    for idx in range(rounds):
        order = orders[idx]
        # Reset rider to available/0 only after prior round verified invariants
        with sf() as db:
            rp = db.get(RiderProfile, rider.id)
            rp.availability_status = RiderAvailability.AVAILABLE
            rp.current_active_order_count = 0
            if idx > 0:
                prev_order = db.get(Order, orders[idx - 1].id)
                if prev_order.order_status == OrderStatus.ASSIGNED:
                    prev_order.order_status = OrderStatus.DELIVERED
            db.commit()

        offer = pg_conc_env["make_offer"](order.id, rider.id, created_at=now)
        barrier = threading.Barrier(4)

        def _race(_i: int, oid: uuid.UUID = offer.id) -> str:
            with sf() as db:
                rp = db.get(RiderProfile, rider.id)
                barrier.wait(timeout=5)
                try:
                    accept_rider_offer(db, rider_profile=rp, offer_id=oid, now=now + timedelta(seconds=1))
                    return "accepted"
                except ConflictError:
                    return "conflict"

        with ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(_race, range(4)))

        assert outcomes.count("accepted") == 1
        assert outcomes.count("conflict") == 3
        with sf() as db:
            assert_dispatch_invariants(db, order_ids=[o.id for o in orders[: idx + 1]], rider_ids=[rider.id])
