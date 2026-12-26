"""Reproducible Tomato Live dispatch load simulator (real PostgreSQL + Memurai + real services).

Usage examples (from D:\\downloads\\tomato\\backend):
    # Quick local smoke simulation
    .\\venv\\Scripts\\python.exe scripts\\dispatch_simulator.py --quick

    # Full default 200-order / 100-rider simulation
    .\\venv\\Scripts\\python.exe scripts\\dispatch_simulator.py --orders 200 --riders 100 --restaurants 10 --customers 50 --capacity 2 --seed 42
"""

import argparse
import hashlib
import hmac
import json
import math
import random
import statistics
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from redis import Redis
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config.settings import get_settings
from app.core.security import hash_password
from app.models import (
    AccountStatus,
    DispatchBatch,
    DispatchBatchOrder,
    DispatchOffer,
    DispatchOfferStatus,
    DispatchOutboxEvent,
    IdempotencyRecord,
    MenuItem,
    Order,
    OrderItem,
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
    WebhookEvent,
)
from app.schemas.order import OrderCreateRequest, OrderItemCreate
from app.schemas.rider import RiderLocationUpdateRequest
from app.services.dispatch_service import accept_rider_offer, expire_overdue_offers, reject_rider_offer
from app.services.order_service import create_order_idempotent, transition_order_status
from app.services.payment_service import initiate_payment, process_payment_webhook
from app.services.rider_location_service import RIDER_GEO_KEY, RIDER_LAST_SEEN_KEY, _meta_key, record_rider_location
from app.services.sla_service import classify_sla_risk
from app.workers.dispatch_worker import run_dispatch_worker_cycle


def _sign_webhook(secret: str, raw_body: bytes, ts: int) -> str:
    signed = f"{ts}.".encode("utf-8") + raw_body
    sig = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


def _jitter(rng: random.Random, lat: float, lng: float, radius_km: float) -> tuple[float, float]:
    angle = rng.uniform(0.0, 2.0 * math.pi)
    dist = rng.uniform(0.05, radius_km)
    dlat = (dist / 111.0) * math.cos(angle)
    dlng = (dist / max(20.0, 111.0 * math.cos(math.radians(lat)))) * math.sin(angle)
    return round(lat + dlat, 6), round(lng + dlng, 6)


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, int(math.ceil((pct / 100.0) * len(ordered))) - 1))
    return round(ordered[k], 2)


def run_simulation(args: argparse.Namespace) -> dict:
    base = get_settings()
    if not base.database_url.startswith("postgresql"):
        raise RuntimeError("DATABASE_URL must be PostgreSQL for dispatch_simulator.py.")

    run_id = uuid.uuid4().hex[:8]
    rng = random.Random(args.seed)
    engine = create_engine(base.database_url, pool_size=12, max_overflow=12, pool_pre_ping=True)
    sf = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    redis = Redis.from_url(base.redis_url, decode_responses=True, socket_connect_timeout=2.0, socket_timeout=3.0)
    redis.ping()

    stream_key = f"sim:dispatch:{run_id}:jobs"
    group_name = f"sim_workers_{run_id}"
    track_prefix = f"sim:tracking:{run_id}:"
    webhook_secret = base.payment_webhook_secret or f"sim-webhook-secret-{run_id}"
    sim_updates = {
        "dispatch_stream_key": stream_key,
        "dispatch_consumer_group": group_name,
        "tracking_channel_prefix": track_prefix,
        "payment_webhook_secret": webhook_secret,
        "dispatch_offer_expiry_seconds": 30,
        "batching_enabled": False,
    }
    if hasattr(base, "dispatch_dlq_stream_key"):
        sim_updates["dispatch_dlq_stream_key"] = f"{stream_key}:dlq"
    sim_settings = base.model_copy(update=sim_updates)

    created_users: list[uuid.UUID] = []
    created_rests: list[uuid.UUID] = []
    created_rps: list[uuid.UUID] = []
    created_orders: list[uuid.UUID] = []
    created_webhook_ids: list[str] = []
    metrics = {
        "run_id": run_id,
        "seed": args.seed,
        "config": {
            "orders": args.orders,
            "riders": args.riders,
            "restaurants": args.restaurants,
            "customers": args.customers,
            "rider_capacity": args.capacity,
            "radius_km": args.radius_km,
            "payment_success_ratio": args.payment_success_ratio,
            "accept_ratio": args.accept_ratio,
        },
        "total_orders_created": 0,
        "paid_orders": 0,
        "unpaid_orders": 0,
        "dispatch_jobs_published": 0,
        "offers_created": 0,
        "offers_accepted": 0,
        "offers_rejected": 0,
        "offers_expired": 0,
        "orders_assigned": 0,
        "orders_delivered": 0,
        "expected_conflicts": 0,
        "failed_operations": 0,
        "conflict_reasons": {},
        "failed_operation_reasons": {},
        "redis_errors": 0,
        "db_errors": 0,
        "sla_risk_counts": {},
    }
    assign_latencies_ms: list[float] = []
    t_start = time.perf_counter()

    try:
        pw_hash = hash_password(f"SimPass-{run_id}!")
        now_dt = datetime.now(timezone.utc)
        rest_items: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID, User]] = []  # (rest_id, item_id, owner_id, owner_user)
        customers: list[User] = []
        riders: list[tuple[User, RiderProfile]] = []

        # 1. Seed real actors in PostgreSQL + initial rider GPS in Redis GEO
        with sf() as db:
            for i in range(args.customers):
                u = User(full_name=f"Sim Cust {i}", email=f"sim-c-{run_id}-{i}@example.invalid", phone_number=f"+9150{i:08d}", password_hash=pw_hash, role=UserRole.CUSTOMER, account_status=AccountStatus.ACTIVE)
                db.add(u)
                db.flush()
                customers.append(u)
                created_users.append(u.id)

            for i in range(args.restaurants):
                ow = User(full_name=f"Sim Own {i}", email=f"sim-o-{run_id}-{i}@example.invalid", phone_number=f"+9151{i:08d}", password_hash=pw_hash, role=UserRole.RESTAURANT, account_status=AccountStatus.ACTIVE)
                db.add(ow)
                db.flush()
                created_users.append(ow.id)
                rlat, rlng = _jitter(rng, args.center_lat, args.center_lng, args.radius_km * 0.7)
                rest = Restaurant(owner_user_id=ow.id, name=f"Sim Rest {run_id}-{i}", address=f"Sim Road {i}", latitude=Decimal(str(rlat)), longitude=Decimal(str(rlng)), operating_status=RestaurantOperatingStatus.OPEN)
                db.add(rest)
                db.flush()
                created_rests.append(rest.id)
                item = MenuItem(restaurant_id=rest.id, name="Sim Bowl", description="Simulator item", price=Decimal("200.00"), is_available=True)
                db.add(item)
                db.flush()
                rest_items.append((rest.id, item.id, ow.id, ow))

            for i in range(args.riders):
                ru = User(full_name=f"Sim Rider {i}", email=f"sim-r-{run_id}-{i}@example.invalid", phone_number=f"+9152{i:08d}", password_hash=pw_hash, role=UserRole.RIDER, account_status=AccountStatus.ACTIVE)
                db.add(ru)
                db.flush()
                created_users.append(ru.id)
                rp = RiderProfile(user_id=ru.id, vehicle_type=VehicleType.MOTORCYCLE, availability_status=RiderAvailability.AVAILABLE, max_order_capacity=args.capacity, current_active_order_count=0)
                db.add(rp)
                db.flush()
                created_rps.append(rp.id)
                riders.append((ru, rp))
            db.commit()

        rider_coords: list[tuple[User, RiderProfile, float, float]] = []
        for ru, rp in riders:
            glat, glng = _jitter(rng, args.center_lat, args.center_lng, args.radius_km)
            rider_coords.append((ru, rp, glat, glng))
            with sf() as db:
                record_rider_location(
                    db, redis, rider_profile=rp, target_user=ru,
                    payload=RiderLocationUpdateRequest(lat=glat, lng=glng),
                    settings=sim_settings, now=now_dt,
                )

        # 2. Concurrent order creation + signed payment webhooks + ready transitions
        # Pre-generate random decisions on the main thread for deterministic, thread-safe seeding.
        order_plans = [
            (
                idx,
                *_jitter(rng, args.center_lat, args.center_lng, args.radius_km),
                rng.random() <= args.payment_success_ratio,
            )
            for idx in range(args.orders)
        ]
        order_ready_ts: dict[uuid.UUID, float] = {}
        paid_order_owner: dict[uuid.UUID, User] = {}

        def _create_and_maybe_pay(plan: tuple[int, float, float, bool]) -> dict:
            idx, dlat, dlng, will_pay = plan
            cust = customers[idx % len(customers)]
            rest_id, item_id, _owner_id, owner_user = rest_items[idx % len(rest_items)]
            try:
                with sf() as db:
                    order_resp, _ = create_order_idempotent(
                        db=db,
                        customer=cust,
                        payload=OrderCreateRequest(
                            restaurant_id=rest_id,
                            items=[OrderItemCreate(menu_item_id=item_id, quantity=1)],
                            delivery_address=f"Sim Drop {idx}",
                            delivery_latitude=Decimal(str(dlat)),
                            delivery_longitude=Decimal(str(dlng)),
                        ),
                        idempotency_key=f"sim-{run_id}-{idx}",
                    )
                    oid = order_resp.id
                    if will_pay:
                        initiate_payment(db=db, customer=cust, order_id=oid)
                        evt_id = f"sim-evt-{run_id}-{idx}"
                        raw = json.dumps({
                            "id": evt_id,
                            "type": "payment.succeeded",
                            "data": {"order_id": str(oid), "amount": float(order_resp.total)},
                        }).encode("utf-8")
                        ts_int = int(time.time())
                        process_payment_webhook(
                            db=db,
                            raw_body=raw,
                            signature_header=_sign_webhook(webhook_secret, raw, ts_int),
                            settings=sim_settings,
                        )
                        transition_order_status(db=db, order_id=oid, target_status=OrderStatus.CONFIRMED, actor=owner_user, redis=redis, settings=sim_settings)
                        transition_order_status(db=db, order_id=oid, target_status=OrderStatus.PREPARING, actor=owner_user, redis=redis, settings=sim_settings)
                        transition_order_status(db=db, order_id=oid, target_status=OrderStatus.READY_FOR_PICKUP, actor=owner_user, redis=redis, settings=sim_settings)
                        return {
                            "ok": True,
                            "order_id": oid,
                            "paid": True,
                            "webhook_id": evt_id,
                            "ready_ts": time.perf_counter(),
                            "owner_user": owner_user,
                        }
                    return {"ok": True, "order_id": oid, "paid": False, "webhook_id": None}
            except Exception as exc:
                return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        with ThreadPoolExecutor(max_workers=max(2, min(8, args.concurrency))) as pool:
            for res in pool.map(_create_and_maybe_pay, order_plans):
                if res["ok"]:
                    oid = res["order_id"]
                    created_orders.append(oid)
                    metrics["total_orders_created"] += 1
                    if res["paid"]:
                        created_webhook_ids.append(res["webhook_id"])
                        order_ready_ts[oid] = res["ready_ts"]
                        paid_order_owner[oid] = res["owner_user"]
                        metrics["paid_orders"] += 1
                    else:
                        metrics["unpaid_orders"] += 1
                else:
                    metrics["failed_operations"] += 1
                    err_key = res["error"][:120]
                    metrics["failed_operation_reasons"][err_key] = metrics["failed_operation_reasons"].get(err_key, 0) + 1

        # 3. Dispatch worker rounds + accept/reject/expiry + simulated rider movement + delivery completion
        riders_by_rp = {rp.id: (ru, rp) for ru, rp in riders}
        for rnd in range(6):
            round_now = now_dt + timedelta(seconds=rnd * 35)
            if rnd > 0:
                # Keep simulated riders actively pinging GPS each round (within 60s threshold).
                for ru, rp, glat, glng in rider_coords:
                    with sf() as db:
                        record_rider_location(
                            db, redis, rider_profile=rp, target_user=ru,
                            payload=RiderLocationUpdateRequest(lat=glat, lng=glng),
                            settings=sim_settings, now=round_now,
                        )
            summary = run_dispatch_worker_cycle(
                sim_settings,
                consumer_name=f"sim-worker-{run_id}",
                session_factory=sf,
                redis_client=redis,
                now=round_now,
                block_ms=10,
            )
            metrics["dispatch_jobs_published"] += summary["outbox_published_count"]
            metrics["offers_expired"] += summary["expired_count"]
            if summary.get("error"):
                metrics["redis_errors"] += 1

            with sf() as db:
                pending_offers = db.scalars(
                    select(DispatchOffer).where(
                        DispatchOffer.order_id.in_(created_orders),
                        DispatchOffer.offer_status == DispatchOfferStatus.PENDING,
                    )
                ).all()
            metrics["offers_created"] += len(pending_offers)

            for offer in pending_offers:
                pair = riders_by_rp.get(offer.rider_id)
                if not pair:
                    continue
                ru, rp = pair
                with sf() as db:
                    try:
                        if rng.random() <= args.accept_ratio:
                            accept_rider_offer(db, rider_profile=rp, offer_id=offer.id, now=now_dt + timedelta(seconds=rnd * 35 + 5), redis=redis, settings=sim_settings)
                            metrics["offers_accepted"] += 1
                            if offer.order_id in order_ready_ts:
                                assign_latencies_ms.append((time.perf_counter() - order_ready_ts[offer.order_id]) * 1000.0)
                        elif rnd % 2 == 0:
                            reject_rider_offer(db, redis, rider_profile=rp, offer_id=offer.id, settings=sim_settings, now=now_dt + timedelta(seconds=rnd * 35 + 5))
                            metrics["offers_rejected"] += 1
                        # Else leave pending so next round expires it cleanly after 30s!
                    except Exception as exc:
                        err_key = f"offer:{type(exc).__name__}: {str(exc)[:100]}"
                        if type(exc).__name__ == "ConflictError":
                            metrics["expected_conflicts"] += 1
                            metrics["conflict_reasons"][err_key] = metrics["conflict_reasons"].get(err_key, 0) + 1
                        else:
                            metrics["failed_operations"] += 1
                            metrics["failed_operation_reasons"][err_key] = metrics["failed_operation_reasons"].get(err_key, 0) + 1

            # Complete assigned orders to free capacity for subsequent waves
            with sf() as db:
                assigned_orders = db.scalars(
                    select(Order).where(Order.id.in_(created_orders), Order.order_status == OrderStatus.ASSIGNED)
                ).all()
            for ord_obj in assigned_orders:
                pair = riders_by_rp.get(ord_obj.assigned_rider_id)
                if not pair:
                    continue
                ru, _ = pair
                with sf() as db:
                    try:
                        transition_order_status(db=db, order_id=ord_obj.id, target_status=OrderStatus.PICKED_UP, actor=ru, redis=redis, settings=sim_settings)
                        transition_order_status(db=db, order_id=ord_obj.id, target_status=OrderStatus.DELIVERED, actor=ru, redis=redis, settings=sim_settings)
                        metrics["orders_delivered"] += 1
                    except Exception as exc:
                        metrics["failed_operations"] += 1
                        err_key = f"deliver:{type(exc).__name__}: {str(exc)[:100]}"
                        metrics["failed_operation_reasons"][err_key] = metrics["failed_operation_reasons"].get(err_key, 0) + 1

            if metrics["paid_orders"] > 0 and metrics["orders_delivered"] >= metrics["paid_orders"]:
                break

        # 4. Invariant verification across PostgreSQL state
        with sf() as db:
            dup_accepted = db.execute(
                select(DispatchOffer.order_id, func.count(DispatchOffer.id))
                .where(DispatchOffer.order_id.in_(created_orders), DispatchOffer.offer_status == DispatchOfferStatus.ACCEPTED)
                .group_by(DispatchOffer.order_id)
                .having(func.count(DispatchOffer.id) > 1)
            ).all()
            over_cap = db.scalars(
                select(RiderProfile).where(
                    RiderProfile.id.in_(created_rps),
                    RiderProfile.current_active_order_count > RiderProfile.max_order_capacity,
                )
            ).all()
            unpaid_assigned = db.scalars(
                select(Order).where(
                    Order.id.in_(created_orders),
                    Order.assigned_rider_id.is_not(None),
                )
            ).all()
            unpaid_dispatched = 0
            for o in unpaid_assigned:
                if o.id not in paid_order_owner:
                    unpaid_dispatched += 1

            metrics["orders_assigned"] = metrics["offers_accepted"]
            metrics["invariants"] = {
                "duplicate_assignments": len(dup_accepted),
                "rider_over_capacity_violations": len(over_cap),
                "unpaid_order_dispatches": unpaid_dispatched,
            }
            for o in db.scalars(select(Order).where(Order.id.in_(created_orders))).all():
                risk, _, _, _, _ = classify_sla_risk(o, settings=sim_settings, now=now_dt)
                metrics["sla_risk_counts"][risk.value] = metrics["sla_risk_counts"].get(risk.value, 0) + 1

        metrics["latency_ms"] = {
            "avg_assignment_ms": round(statistics.mean(assign_latencies_ms), 2) if assign_latencies_ms else None,
            "p50_ms": _percentile(assign_latencies_ms, 50),
            "p95_ms": _percentile(assign_latencies_ms, 95),
            "p99_ms": _percentile(assign_latencies_ms, 99),
        }
        metrics["duration_seconds"] = round(time.perf_counter() - t_start, 2)
        return metrics
    finally:
        # Clean up isolated Redis keys (NEVER flush DB)
        try:
            for k in [stream_key, f"{stream_key}:dlq"]:
                redis.delete(k)
            for k in redis.keys(f"{track_prefix}*"):
                redis.delete(k)
            for rp_id in created_rps:
                redis.zrem(RIDER_GEO_KEY, str(rp_id))
                redis.hdel(RIDER_LAST_SEEN_KEY, str(rp_id))
                redis.delete(_meta_key(rp_id))
        except Exception:
            pass
        redis.close()

        # Clean up simulated PostgreSQL rows cleanly
        with sf() as db:
            if created_orders:
                db.execute(delete(DispatchOutboxEvent).where(DispatchOutboxEvent.aggregate_id.in_(created_orders)))
                db.execute(delete(OrderStatusHistory).where(OrderStatusHistory.order_id.in_(created_orders)))
                db.execute(delete(OrderItem).where(OrderItem.order_id.in_(created_orders)))
                db.execute(delete(Payment).where(Payment.order_id.in_(created_orders)))
                db.execute(delete(DispatchOffer).where(DispatchOffer.order_id.in_(created_orders)))
                db.execute(delete(DispatchBatchOrder).where(DispatchBatchOrder.order_id.in_(created_orders)))
                db.execute(delete(Order).where(Order.id.in_(created_orders)))
            if created_webhook_ids:
                db.execute(delete(WebhookEvent).where(WebhookEvent.provider_event_id.in_(created_webhook_ids)))
            if created_users:
                db.execute(delete(IdempotencyRecord).where(IdempotencyRecord.user_id.in_(created_users)))
            if created_rps:
                db.execute(delete(RiderLocation).where(RiderLocation.rider_id.in_(created_rps)))
                db.execute(delete(DispatchBatch).where(DispatchBatch.rider_id.in_(created_rps)))
                db.execute(delete(RiderProfile).where(RiderProfile.id.in_(created_rps)))
            if created_rests:
                db.execute(delete(MenuItem).where(MenuItem.restaurant_id.in_(created_rests)))
                db.execute(delete(Restaurant).where(Restaurant.id.in_(created_rests)))
            if created_users:
                db.execute(delete(User).where(User.id.in_(created_users)))
            db.commit()
        engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description="Tomato Live dispatch load simulator")
    parser.add_argument("--quick", action="store_true", help="Run a fast local smoke simulation (20 orders, 10 riders).")
    parser.add_argument("--orders", type=int, default=200)
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--restaurants", type=int, default=10)
    parser.add_argument("--customers", type=int, default=50)
    parser.add_argument("--capacity", type=int, default=2)
    parser.add_argument("--radius-km", type=float, default=2.5)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--payment-success-ratio", type=float, default=0.9)
    parser.add_argument("--accept-ratio", type=float, default=0.8)
    parser.add_argument("--center-lat", type=float, default=28.199)
    parser.add_argument("--center-lng", type=float, default=76.619)
    args = parser.parse_args()

    if args.quick:
        args.orders = 20
        args.riders = 10
        args.restaurants = 3
        args.customers = 5

    report = run_simulation(args)
    print(json.dumps(report, indent=2))
    inv = report.get("invariants", {})
    if (
        inv.get("duplicate_assignments", 0) > 0
        or inv.get("rider_over_capacity_violations", 0) > 0
        or inv.get("unpaid_order_dispatches", 0) > 0
    ):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
