"""Idempotent demo data seeding script for Tomato Live evaluator environments.

Usage (from D:\\downloads\\tomato\\backend):
    .\\venv\\Scripts\\python.exe -m scripts.seed_demo
    .\\venv\\Scripts\\python.exe -m scripts.seed_demo --reset
    .\\venv\\Scripts\\python.exe -m scripts.seed_demo --confirm-production

Safety guarantees:
- Never runs automatically on FastAPI startup.
- Refuses to write when ENVIRONMENT=production unless --confirm-production is passed.
- Never overwrites an existing user's password hash, role, or account status.
- Never logs or prints DATABASE_URL, JWT secrets, payment secrets, or password hashes.
- Idempotent across repeated executions (unique emails, idempotency keys, event IDs).
- Does NOT fabricate completed background dispatch; ready orders enqueue a real
  pending DispatchOutboxEvent for the standalone dispatch worker (`app.workers.dispatch_worker`).
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

# Ensure backend package root is importable when invoked as a script.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from redis import Redis
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config.settings import Settings, get_settings
from app.core.constants import (
    DEFAULT_DELIVERY_FEE,
    DEMO_CUSTOMER_EMAIL,
    DEMO_EMAIL_DOMAIN,
    DEMO_ORDER_KEY_PREFIX,
    READ_ONLY_DEMO_ADMIN_EMAIL,
)
from app.core.security import hash_password
from app.database.redis import init_redis
from app.database.session import create_db_engine
from app.models.dispatch import DispatchOffer, DispatchOutboxEvent
from app.models.enums import (
    AccountStatus,
    ConversationStatus,
    DispatchOfferStatus,
    OrderStatus,
    OutboxEventStatus,
    PaymentStatus,
    RestaurantOperatingStatus,
    RiderAvailability,
    UserRole,
    VehicleType,
)
from app.models.order import Order, OrderItem, OrderStatusHistory
from app.models.payment import Payment
from app.models.restaurant import MenuItem, Restaurant
from app.models.rider import RiderLocation, RiderProfile
from app.models.support import SupportConversation, SupportMessage
from app.models.user import User
from app.services.rider_location_service import (
    RIDER_GEO_KEY,
    RIDER_LAST_SEEN_KEY,
    _meta_key,
)

DEMO_TX_PREFIX = "demo-tx-"
DEMO_OUTBOX_PREFIX = "demo-outbox-"
MIN_PROD_DEMO_PASSWORD_LENGTH = 12


@dataclass(frozen=True)
class DemoUserSpec:
    key: str
    full_name: str
    email: str
    phone_number: str
    role: UserRole
    password_env: str
    default_password: str | None


DEMO_USERS: tuple[DemoUserSpec, ...] = (
    DemoUserSpec(
        key="customer",
        full_name="Priya Sharma (Demo Customer)",
        email=DEMO_CUSTOMER_EMAIL,
        phone_number="+919810000101",
        role=UserRole.CUSTOMER,
        password_env="DEMO_CUSTOMER_PASSWORD",
        default_password=None,
    ),
    DemoUserSpec(
        key="restaurant",
        full_name="Arjun Mehta (Demo Restaurant)",
        email=f"restaurant.demo@{DEMO_EMAIL_DOMAIN}",
        phone_number="+919810000102",
        role=UserRole.RESTAURANT,
        password_env="DEMO_RESTAURANT_PASSWORD",
        default_password=None,
    ),
    DemoUserSpec(
        key="rider",
        full_name="Kabir Rao (Demo Rider)",
        email=f"rider.demo@{DEMO_EMAIL_DOMAIN}",
        phone_number="+919810000103",
        role=UserRole.RIDER,
        password_env="DEMO_RIDER_PASSWORD",
        default_password=None,
    ),
    DemoUserSpec(
        key="admin",
        full_name="Neha Verma (Demo Admin - Read Only)",
        email=READ_ONLY_DEMO_ADMIN_EMAIL,
        phone_number="+919810000104",
        role=UserRole.ADMIN,
        password_env="DEMO_ADMIN_PASSWORD",
        default_password=None,
    ),
    # Supporting catalog/fleet accounts so customer catalog and rider pool look realistic.
    DemoUserSpec(
        key="partner_pizza",
        full_name="Rohan Kapoor (Crust & Ember)",
        email=f"partner.pizza.demo@{DEMO_EMAIL_DOMAIN}",
        phone_number="+919810000201",
        role=UserRole.RESTAURANT,
        password_env="DEMO_RESTAURANT_PASSWORD",
        default_password=None,
    ),
    DemoUserSpec(
        key="partner_noodle",
        full_name="Mei Lin (Noodle Harbor)",
        email=f"partner.noodle.demo@{DEMO_EMAIL_DOMAIN}",
        phone_number="+919810000202",
        role=UserRole.RESTAURANT,
        password_env="DEMO_RESTAURANT_PASSWORD",
        default_password=None,
    ),
    DemoUserSpec(
        key="rider2",
        full_name="Vikram Nair (Demo Rider 2)",
        email=f"rider2.demo@{DEMO_EMAIL_DOMAIN}",
        phone_number="+919810000301",
        role=UserRole.RIDER,
        password_env="DEMO_RIDER_PASSWORD",
        default_password=None,
    ),
    DemoUserSpec(
        key="rider3",
        full_name="Ananya Iyer (Demo Rider 3)",
        email=f"rider3.demo@{DEMO_EMAIL_DOMAIN}",
        phone_number="+919810000302",
        role=UserRole.RIDER,
        password_env="DEMO_RIDER_PASSWORD",
        default_password=None,
    ),
)

RESTAURANT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "key": "saffron",
        "owner_key": "restaurant",
        "name": "Saffron Spice Kitchen",
        "description": "North Indian curries, slow-cooked biryanis, and fresh tandoor breads.",
        "address": "100 Feet Road, Indiranagar, Bengaluru",
        "latitude": Decimal("12.971890"),
        "longitude": Decimal("77.641150"),
        "status": RestaurantOperatingStatus.OPEN,
        "menu": (
            ("Paneer Tikka Masala", "Char-grilled cottage cheese in spiced tomato-cashew gravy.", Decimal("320.00")),
            ("Hyderabadi Veg Biryani", "Aromatic basmati rice layered with saffron and mint raita.", Decimal("280.00")),
            ("Garlic Butter Naan", "Clay-oven flatbread brushed with roasted garlic butter.", Decimal("65.00")),
            ("Mango Lassi", "Chilled Alphonso mango yogurt cooler.", Decimal("110.00")),
        ),
    },
    {
        "key": "pizza",
        "owner_key": "partner_pizza",
        "name": "Crust & Ember Pizzeria",
        "description": "Neapolitan wood-fired sourdough pizzas and Italian desserts.",
        "address": "12th Main Road, HAL 2nd Stage, Bengaluru",
        "latitude": Decimal("12.975200"),
        "longitude": Decimal("77.638900"),
        "status": RestaurantOperatingStatus.OPEN,
        "menu": (
            ("Margherita Wood-Fired Pizza", "San Marzano tomato sauce, fior di latte, fresh basil.", Decimal("390.00")),
            ("Truffle Mushroom Pizza", "Roasted wild mushrooms, mozzarella, truffle oil drizzle.", Decimal("490.00")),
            ("Crispy Garlic Bread", "Herb butter sourdough strips with marinara dip.", Decimal("180.00")),
            ("Tiramisu Cup", "Espresso-soaked savoiardi layered with mascarpone cream.", Decimal("210.00")),
        ),
    },
    {
        "key": "noodle",
        "owner_key": "partner_noodle",
        "name": "Noodle Harbor Express",
        "description": "Wok-tossed noodles, steamed dim sum, and crisp Asian small plates.",
        "address": "CMH Road, Ulsoor, Bengaluru",
        "latitude": Decimal("12.968400"),
        "longitude": Decimal("77.644200"),
        "status": RestaurantOperatingStatus.OPEN,
        "menu": (
            ("Spicy Chili Garlic Noodles", "Hand-pulled noodles tossed with roasted chili crisp.", Decimal("270.00")),
            ("Dim Sum Basket", "Six steamed vegetable dumplings with ginger-soy dip.", Decimal("240.00")),
            ("Crispy Corn & Pepper", "Wok-fried sweet corn with cracked black pepper and scallions.", Decimal("195.00")),
            ("Iced Jasmine Tea", "Lightly sweetened cold-brewed jasmine green tea.", Decimal("95.00")),
        ),
    },
)

RIDER_SPECS: tuple[dict[str, Any], ...] = (
    {
        "user_key": "rider",
        "vehicle_type": VehicleType.MOTORCYCLE,
        "availability_status": RiderAvailability.AVAILABLE,
        "max_order_capacity": 3,
        "current_active_order_count": 2,
        "latitude": Decimal("12.972400"),
        "longitude": Decimal("77.640600"),
    },
    {
        "user_key": "rider2",
        "vehicle_type": VehicleType.SCOOTER,
        "availability_status": RiderAvailability.AVAILABLE,
        "max_order_capacity": 2,
        "current_active_order_count": 0,
        "latitude": Decimal("12.974600"),
        "longitude": Decimal("77.639500"),
    },
    {
        "user_key": "rider3",
        "vehicle_type": VehicleType.BICYCLE,
        "availability_status": RiderAvailability.OFFLINE,
        "max_order_capacity": 1,
        "current_active_order_count": 0,
        "latitude": Decimal("12.969100"),
        "longitude": Decimal("77.643800"),
    },
)


def _resolve_password(spec: DemoUserSpec, *, settings: Settings) -> str:
    """Resolve demo password strictly from environment variables (never printed or logged)."""
    env_value = os.environ.get(spec.password_env, "").strip()
    if not env_value:
        raise RuntimeError(
            f"Missing required environment variable {spec.password_env} for creating "
            f"demo account '{spec.email}'. No hardcoded demo passwords are used."
        )
    min_len = MIN_PROD_DEMO_PASSWORD_LENGTH if settings.is_production else 8
    if len(env_value) < min_len:
        raise RuntimeError(
            f"Environment variable {spec.password_env} must be at least {min_len} characters."
        )
    return env_value


def _build_order_specs() -> list[dict[str, Any]]:
    return [
        {
            "key": f"{DEMO_ORDER_KEY_PREFIX}delivered-1",
            "restaurant_key": "saffron",
            "rider_key": "rider",
            "status": OrderStatus.DELIVERED,
            "payment_status": PaymentStatus.SUCCESSFUL,
            "history": [
                (None, OrderStatus.PENDING, "customer"),
                (OrderStatus.PENDING, OrderStatus.CONFIRMED, "restaurant"),
                (OrderStatus.CONFIRMED, OrderStatus.PREPARING, "restaurant"),
                (OrderStatus.PREPARING, OrderStatus.READY_FOR_PICKUP, "restaurant"),
                (OrderStatus.READY_FOR_PICKUP, OrderStatus.ASSIGNED, "rider"),
                (OrderStatus.ASSIGNED, OrderStatus.PICKED_UP, "rider"),
                (OrderStatus.PICKED_UP, OrderStatus.IN_TRANSIT, "rider"),
                (OrderStatus.IN_TRANSIT, OrderStatus.DELIVERED, "rider"),
            ],
            "items": [("Paneer Tikka Masala", 1), ("Garlic Butter Naan", 2)],
            "offer_status": DispatchOfferStatus.ACCEPTED,
            "minutes_ago": 180,
            "address": "42 Defense Colony, Indiranagar, Bengaluru",
            "lat": Decimal("12.967500"),
            "lng": Decimal("77.637200"),
        },
        {
            "key": f"{DEMO_ORDER_KEY_PREFIX}delivered-2",
            "restaurant_key": "pizza",
            "rider_key": "rider2",
            "status": OrderStatus.DELIVERED,
            "payment_status": PaymentStatus.SUCCESSFUL,
            "history": [
                (None, OrderStatus.PENDING, "customer"),
                (OrderStatus.PENDING, OrderStatus.CONFIRMED, "partner_pizza"),
                (OrderStatus.CONFIRMED, OrderStatus.PREPARING, "partner_pizza"),
                (OrderStatus.PREPARING, OrderStatus.READY_FOR_PICKUP, "partner_pizza"),
                (OrderStatus.READY_FOR_PICKUP, OrderStatus.ASSIGNED, "rider2"),
                (OrderStatus.ASSIGNED, OrderStatus.PICKED_UP, "rider2"),
                (OrderStatus.PICKED_UP, OrderStatus.DELIVERED, "rider2"),
            ],
            "items": [("Margherita Wood-Fired Pizza", 1), ("Tiramisu Cup", 1)],
            "offer_status": DispatchOfferStatus.ACCEPTED,
            "minutes_ago": 120,
            "address": "18 Cambridge Road, Ulsoor, Bengaluru",
            "lat": Decimal("12.976800"),
            "lng": Decimal("77.631100"),
        },
        {
            "key": f"{DEMO_ORDER_KEY_PREFIX}in-transit-1",
            "restaurant_key": "saffron",
            "rider_key": "rider",
            "status": OrderStatus.IN_TRANSIT,
            "payment_status": PaymentStatus.SUCCESSFUL,
            "history": [
                (None, OrderStatus.PENDING, "customer"),
                (OrderStatus.PENDING, OrderStatus.CONFIRMED, "restaurant"),
                (OrderStatus.CONFIRMED, OrderStatus.PREPARING, "restaurant"),
                (OrderStatus.PREPARING, OrderStatus.READY_FOR_PICKUP, "restaurant"),
                (OrderStatus.READY_FOR_PICKUP, OrderStatus.ASSIGNED, "rider"),
                (OrderStatus.ASSIGNED, OrderStatus.PICKED_UP, "rider"),
                (OrderStatus.PICKED_UP, OrderStatus.IN_TRANSIT, "rider"),
            ],
            "items": [("Hyderabadi Veg Biryani", 1), ("Mango Lassi", 2)],
            "offer_status": DispatchOfferStatus.ACCEPTED,
            "minutes_ago": 28,
            "address": "42 Defense Colony, Indiranagar, Bengaluru",
            "lat": Decimal("12.967500"),
            "lng": Decimal("77.637200"),
        },
        {
            "key": f"{DEMO_ORDER_KEY_PREFIX}assigned-1",
            "restaurant_key": "saffron",
            "rider_key": "rider",
            "status": OrderStatus.ASSIGNED,
            "payment_status": PaymentStatus.SUCCESSFUL,
            "history": [
                (None, OrderStatus.PENDING, "customer"),
                (OrderStatus.PENDING, OrderStatus.CONFIRMED, "restaurant"),
                (OrderStatus.CONFIRMED, OrderStatus.PREPARING, "restaurant"),
                (OrderStatus.PREPARING, OrderStatus.READY_FOR_PICKUP, "restaurant"),
                (OrderStatus.READY_FOR_PICKUP, OrderStatus.ASSIGNED, "rider"),
            ],
            "items": [("Paneer Tikka Masala", 1), ("Hyderabadi Veg Biryani", 1)],
            "offer_status": DispatchOfferStatus.ACCEPTED,
            "minutes_ago": 18,
            "address": "77 Domlur Layout, Bengaluru",
            "lat": Decimal("12.961400"),
            "lng": Decimal("77.638700"),
        },
        {
            "key": f"{DEMO_ORDER_KEY_PREFIX}ready-1",
            "restaurant_key": "saffron",
            "rider_key": None,
            "status": OrderStatus.READY_FOR_PICKUP,
            "payment_status": PaymentStatus.SUCCESSFUL,
            "history": [
                (None, OrderStatus.PENDING, "customer"),
                (OrderStatus.PENDING, OrderStatus.CONFIRMED, "restaurant"),
                (OrderStatus.CONFIRMED, OrderStatus.PREPARING, "restaurant"),
                (OrderStatus.PREPARING, OrderStatus.READY_FOR_PICKUP, "restaurant"),
            ],
            "items": [("Garlic Butter Naan", 3), ("Mango Lassi", 1)],
            "offer_status": None,
            "outbox_event_id": f"{DEMO_OUTBOX_PREFIX}ready-1",
            "minutes_ago": 12,
            "address": "42 Defense Colony, Indiranagar, Bengaluru",
            "lat": Decimal("12.967500"),
            "lng": Decimal("77.637200"),
        },
        {
            "key": f"{DEMO_ORDER_KEY_PREFIX}preparing-1",
            "restaurant_key": "saffron",
            "rider_key": None,
            "status": OrderStatus.PREPARING,
            "payment_status": PaymentStatus.SUCCESSFUL,
            "history": [
                (None, OrderStatus.PENDING, "customer"),
                (OrderStatus.PENDING, OrderStatus.CONFIRMED, "restaurant"),
                (OrderStatus.CONFIRMED, OrderStatus.PREPARING, "restaurant"),
            ],
            "items": [("Paneer Tikka Masala", 2), ("Garlic Butter Naan", 2)],
            "offer_status": None,
            "minutes_ago": 9,
            "address": "11 ESI Hospital Road, Indiranagar, Bengaluru",
            "lat": Decimal("12.976200"),
            "lng": Decimal("77.645100"),
        },
        {
            "key": f"{DEMO_ORDER_KEY_PREFIX}confirmed-1",
            "restaurant_key": "saffron",
            "rider_key": None,
            "status": OrderStatus.CONFIRMED,
            "payment_status": PaymentStatus.SUCCESSFUL,
            "history": [
                (None, OrderStatus.PENDING, "customer"),
                (OrderStatus.PENDING, OrderStatus.CONFIRMED, "restaurant"),
            ],
            "items": [("Hyderabadi Veg Biryani", 2)],
            "offer_status": None,
            "minutes_ago": 6,
            "address": "42 Defense Colony, Indiranagar, Bengaluru",
            "lat": Decimal("12.967500"),
            "lng": Decimal("77.637200"),
        },
        {
            "key": f"{DEMO_ORDER_KEY_PREFIX}pending-paid-1",
            "restaurant_key": "saffron",
            "rider_key": None,
            "status": OrderStatus.PENDING,
            "payment_status": PaymentStatus.SUCCESSFUL,
            "history": [
                (None, OrderStatus.PENDING, "customer"),
            ],
            "items": [("Paneer Tikka Masala", 1), ("Mango Lassi", 1)],
            "offer_status": None,
            "minutes_ago": 3,
            "address": "42 Defense Colony, Indiranagar, Bengaluru",
            "lat": Decimal("12.967500"),
            "lng": Decimal("77.637200"),
        },
        {
            "key": f"{DEMO_ORDER_KEY_PREFIX}cancelled-1",
            "restaurant_key": "noodle",
            "rider_key": None,
            "status": OrderStatus.CANCELLED,
            "payment_status": PaymentStatus.REFUNDED,
            "history": [
                (None, OrderStatus.PENDING, "customer"),
                (OrderStatus.PENDING, OrderStatus.CANCELLED, "customer"),
            ],
            "items": [("Spicy Chili Garlic Noodles", 1), ("Dim Sum Basket", 1)],
            "offer_status": None,
            "minutes_ago": 95,
            "address": "42 Defense Colony, Indiranagar, Bengaluru",
            "lat": Decimal("12.967500"),
            "lng": Decimal("77.637200"),
        },
    ]


def _guard_environment(
    settings: Settings,
    confirm_production: bool,
    *,
    is_reset: bool = False,
    confirm_production_reset: bool = False,
) -> None:
    if settings.is_production and not confirm_production:
        raise RuntimeError(
            "Refusing to run demo seed in ENVIRONMENT=production without --confirm-production."
        )
    if is_reset and settings.is_production and not confirm_production_reset:
        raise RuntimeError(
            "Refusing to reset demo orders in ENVIRONMENT=production without --confirm-production-reset."
        )


def reset_demo_orders(
    db: Session,
    *,
    settings: Settings,
    confirm_production: bool = False,
    confirm_production_reset: bool = False,
) -> dict[str, int]:
    """Delete only demo-seeded orders and their child records (preserves all non-demo data)."""
    _guard_environment(
        settings,
        confirm_production,
        is_reset=True,
        confirm_production_reset=confirm_production_reset,
    )

    customer = db.scalar(
        select(User).where(User.email == f"customer.demo@{DEMO_EMAIL_DOMAIN}")
    )
    if customer is None:
        return {"orders_deleted": 0, "conversations_deleted": 0, "outbox_deleted": 0}

    demo_order_ids = list(
        db.scalars(
            select(Order.id).where(
                Order.customer_user_id == customer.id,
                Order.idempotency_key.like(f"{DEMO_ORDER_KEY_PREFIX}%"),
            )
        ).all()
    )

    conversations_deleted = 0
    outbox_deleted = 0
    if demo_order_ids:
        conv_ids = list(
            db.scalars(
                select(SupportConversation.id).where(
                    SupportConversation.order_id.in_(demo_order_ids)
                )
            ).all()
        )
        if conv_ids:
            db.execute(delete(SupportMessage).where(SupportMessage.conversation_id.in_(conv_ids)))
            conversations_deleted = (
                db.execute(
                    delete(SupportConversation).where(SupportConversation.id.in_(conv_ids))
                ).rowcount
                or 0
            )
        db.execute(delete(DispatchOffer).where(DispatchOffer.order_id.in_(demo_order_ids)))
        outbox_deleted = (
            db.execute(
                delete(DispatchOutboxEvent).where(
                    DispatchOutboxEvent.aggregate_id.in_(demo_order_ids)
                )
            ).rowcount
            or 0
        )
        db.execute(delete(Payment).where(Payment.order_id.in_(demo_order_ids)))
        db.execute(delete(OrderStatusHistory).where(OrderStatusHistory.order_id.in_(demo_order_ids)))
        db.execute(delete(OrderItem).where(OrderItem.order_id.in_(demo_order_ids)))
        db.execute(delete(Order).where(Order.id.in_(demo_order_ids)))

    # Keep primary demo rider active count accurate after clearing demo orders.
    rider_user = db.scalar(select(User).where(User.email == f"rider.demo@{DEMO_EMAIL_DOMAIN}"))
    if rider_user is not None:
        rp = db.scalar(select(RiderProfile).where(RiderProfile.user_id == rider_user.id))
        if rp is not None:
            active_remaining = (
                db.scalar(
                    select(Order.id).where(
                        Order.assigned_rider_id == rp.id,
                        Order.order_status.in_(
                            (OrderStatus.ASSIGNED, OrderStatus.PICKED_UP, OrderStatus.IN_TRANSIT)
                        ),
                    )
                )
                is not None
            )
            if not active_remaining:
                rp.current_active_order_count = 0

    db.commit()
    return {
        "orders_deleted": len(demo_order_ids),
        "conversations_deleted": int(conversations_deleted),
        "outbox_deleted": int(outbox_deleted),
    }


def seed_demo(
    db: Session,
    *,
    settings: Settings,
    redis_client: Redis | None = None,
    confirm_production: bool = False,
) -> dict[str, Any]:
    """Idempotently seed demo users, restaurants, menus, riders, orders, and support chat.

    Never overwrites existing users' passwords, roles, or account statuses.
    """
    _guard_environment(settings, confirm_production)

    now = datetime.now(timezone.utc)
    summary: dict[str, Any] = {
        "users_created": 0,
        "users_existing": 0,
        "restaurants_created": 0,
        "menu_items_created": 0,
        "riders_created": 0,
        "orders_created": 0,
        "orders_existing": 0,
        "payments_created": 0,
        "offers_created": 0,
        "outbox_events_created": 0,
        "support_conversations_created": 0,
        "redis_geo_seeded": 0,
        "dispatch_worker_note": (
            "Live background dispatch for READY orders requires the separate "
            "`python -m app.workers.dispatch_worker` process and a reachable Redis instance."
        ),
    }

    # 1. Users (never overwrite existing password/role/status).
    users: dict[str, User] = {}
    pw_hash_cache: dict[str, str] = {}
    for spec in DEMO_USERS:
        existing = db.scalar(select(User).where(User.email == spec.email))
        if existing is not None:
            users[spec.key] = existing
            summary["users_existing"] += 1
            continue
        raw_password = _resolve_password(spec, settings=settings)
        if raw_password not in pw_hash_cache:
            pw_hash_cache[raw_password] = hash_password(raw_password)
        user = User(
            full_name=spec.full_name,
            email=spec.email,
            phone_number=spec.phone_number,
            password_hash=pw_hash_cache[raw_password],
            role=spec.role,
            account_status=AccountStatus.ACTIVE,
        )
        db.add(user)
        db.flush()
        users[spec.key] = user
        summary["users_created"] += 1

    # 2. Restaurants and menu items.
    restaurants: dict[str, Restaurant] = {}
    menu_lookup: dict[tuple[str, str], MenuItem] = {}
    for rspec in RESTAURANT_SPECS:
        owner = users[rspec["owner_key"]]
        restaurant = db.scalar(
            select(Restaurant).where(
                Restaurant.owner_user_id == owner.id,
                Restaurant.name == rspec["name"],
            )
        )
        if restaurant is None:
            restaurant = Restaurant(
                owner_user_id=owner.id,
                name=rspec["name"],
                description=rspec["description"],
                address=rspec["address"],
                latitude=rspec["latitude"],
                longitude=rspec["longitude"],
                operating_status=rspec["status"],
            )
            db.add(restaurant)
            db.flush()
            summary["restaurants_created"] += 1
        restaurants[rspec["key"]] = restaurant

        for item_name, description, price in rspec["menu"]:
            item = db.scalar(
                select(MenuItem).where(
                    MenuItem.restaurant_id == restaurant.id,
                    MenuItem.name == item_name,
                )
            )
            if item is None:
                item = MenuItem(
                    restaurant_id=restaurant.id,
                    name=item_name,
                    description=description,
                    price=price,
                    is_available=True,
                )
                db.add(item)
                db.flush()
                summary["menu_items_created"] += 1
            menu_lookup[(rspec["key"], item_name)] = item

    # 3. Rider profiles and initial GPS history (do not reset existing rider state).
    riders: dict[str, RiderProfile] = {}
    available_geo_points: list[tuple[RiderProfile, Decimal, Decimal]] = []
    for rpspec in RIDER_SPECS:
        user = users[rpspec["user_key"]]
        rp = db.scalar(select(RiderProfile).where(RiderProfile.user_id == user.id))
        if rp is None:
            rp = RiderProfile(
                user_id=user.id,
                vehicle_type=rpspec["vehicle_type"],
                availability_status=rpspec["availability_status"],
                max_order_capacity=rpspec["max_order_capacity"],
                current_active_order_count=rpspec["current_active_order_count"],
            )
            db.add(rp)
            db.flush()
            db.add(
                RiderLocation(
                    rider_id=rp.id,
                    latitude=rpspec["latitude"],
                    longitude=rpspec["longitude"],
                    recorded_at=now,
                )
            )
            summary["riders_created"] += 1
        riders[rpspec["user_key"]] = rp
        if rpspec["availability_status"] == RiderAvailability.AVAILABLE:
            available_geo_points.append((rp, rpspec["latitude"], rpspec["longitude"]))

    # 4. Orders across lifecycle states with payments, history, offers, and outbox rows.
    customer = users["customer"]
    created_orders: dict[str, Order] = {}
    for ospec in _build_order_specs():
        order = db.scalar(
            select(Order).where(
                Order.customer_user_id == customer.id,
                Order.idempotency_key == ospec["key"],
            )
        )
        if order is not None:
            created_orders[ospec["key"]] = order
            summary["orders_existing"] += 1
            continue

        restaurant = restaurants[ospec["restaurant_key"]]
        rider_profile = riders[ospec["rider_key"]] if ospec["rider_key"] else None
        order_time = now - timedelta(minutes=ospec["minutes_ago"])

        line_items: list[tuple[MenuItem, int, Decimal]] = []
        subtotal = Decimal("0.00")
        for item_name, qty in ospec["items"]:
            menu_item = menu_lookup[(ospec["restaurant_key"], item_name)]
            item_subtotal = menu_item.price * qty
            subtotal += item_subtotal
            line_items.append((menu_item, qty, item_subtotal))

        delivery_fee = DEFAULT_DELIVERY_FEE
        total = subtotal + delivery_fee

        order = Order(
            customer_user_id=customer.id,
            restaurant_id=restaurant.id,
            assigned_rider_id=rider_profile.id if rider_profile is not None else None,
            order_status=ospec["status"],
            subtotal=subtotal,
            delivery_fee=delivery_fee,
            total=total,
            delivery_address=ospec["address"],
            delivery_latitude=ospec["lat"],
            delivery_longitude=ospec["lng"],
            idempotency_key=ospec["key"],
            created_at=order_time,
            updated_at=order_time,
        )
        db.add(order)
        db.flush()

        for menu_item, qty, item_subtotal in line_items:
            db.add(
                OrderItem(
                    order_id=order.id,
                    menu_item_id=menu_item.id,
                    quantity=qty,
                    unit_price=menu_item.price,
                    item_subtotal=item_subtotal,
                )
            )

        for idx, (prev_status, new_status, actor_key) in enumerate(ospec["history"]):
            db.add(
                OrderStatusHistory(
                    order_id=order.id,
                    previous_status=prev_status,
                    new_status=new_status,
                    changed_by_user_id=users[actor_key].id,
                    created_at=order_time + timedelta(seconds=idx * 30),
                )
            )

        tx_id = f"{DEMO_TX_PREFIX}{ospec['key'].removeprefix(DEMO_ORDER_KEY_PREFIX)}"
        if db.scalar(select(Payment.id).where(Payment.provider_transaction_id == tx_id)) is None:
            db.add(
                Payment(
                    order_id=order.id,
                    payment_provider="sandbox",
                    provider_transaction_id=tx_id,
                    amount=total,
                    payment_status=ospec["payment_status"],
                    created_at=order_time,
                    updated_at=order_time,
                )
            )
            summary["payments_created"] += 1

        if ospec["offer_status"] is not None and rider_profile is not None:
            offer_created_at = order_time + timedelta(minutes=2)
            db.add(
                DispatchOffer(
                    order_id=order.id,
                    rider_id=rider_profile.id,
                    offer_status=ospec["offer_status"],
                    expires_at=offer_created_at + timedelta(seconds=30),
                    accepted_at=(
                        offer_created_at + timedelta(seconds=10)
                        if ospec["offer_status"] == DispatchOfferStatus.ACCEPTED
                        else None
                    ),
                    created_at=offer_created_at,
                )
            )
            summary["offers_created"] += 1

        outbox_event_id = ospec.get("outbox_event_id")
        if outbox_event_id:
            existing_event = db.scalar(
                select(DispatchOutboxEvent.id).where(
                    DispatchOutboxEvent.event_id == outbox_event_id
                )
            )
            if existing_event is None:
                db.add(
                    DispatchOutboxEvent(
                        event_id=outbox_event_id,
                        event_type="order_ready",
                        aggregate_type="order",
                        aggregate_id=order.id,
                        payload={
                            "event_id": outbox_event_id,
                            "event_type": "order_ready",
                            "order_id": str(order.id),
                            "restaurant_id": str(restaurant.id),
                            "restaurant_lat": str(restaurant.latitude),
                            "restaurant_lng": str(restaurant.longitude),
                        },
                        status=OutboxEventStatus.PENDING,
                        attempts=0,
                    )
                )
                summary["outbox_events_created"] += 1

        created_orders[ospec["key"]] = order
        summary["orders_created"] += 1

    # 5. Seed one grounded support conversation tied to the in-transit order.
    in_transit_order = created_orders.get(f"{DEMO_ORDER_KEY_PREFIX}in-transit-1")
    if in_transit_order is not None:
        existing_conv = db.scalar(
            select(SupportConversation).where(
                SupportConversation.customer_user_id == customer.id,
                SupportConversation.order_id == in_transit_order.id,
            )
        )
        if existing_conv is None:
            conv = SupportConversation(
                customer_user_id=customer.id,
                order_id=in_transit_order.id,
                conversation_status=ConversationStatus.OPEN,
            )
            db.add(conv)
            db.flush()
            db.add(
                SupportMessage(
                    conversation_id=conv.id,
                    sender_role="customer",
                    content="Where is my biryani order right now?",
                    order_id=in_transit_order.id,
                )
            )
            db.add(
                SupportMessage(
                    conversation_id=conv.id,
                    sender_role="assistant",
                    content=(
                        "Your order from Saffron Spice Kitchen is currently IN TRANSIT "
                        "(external status: PICKED_UP) with an assigned rider heading to your "
                        "delivery address. You can view live location updates in the tracking panel."
                    ),
                    order_id=in_transit_order.id,
                    delay_category="ON_TRACK",
                    tools_used=["get_order_status", "get_rider_eta"],
                    grounded_in_order_data=True,
                    provider="deterministic_fallback",
                )
            )
            summary["support_conversations_created"] += 1

    db.commit()

    # 6. Best-effort Redis GEO seeding for available demo riders (never fakes dispatch).
    if redis_client is not None and available_geo_points:
        now_ts = now.timestamp()
        try:
            pipe = redis_client.pipeline(transaction=False)
            for rp, rlat, rlng in available_geo_points:
                rid_s = str(rp.id)
                pipe.geoadd(RIDER_GEO_KEY, (float(rlng), float(rlat), rid_s))
                pipe.hset(RIDER_LAST_SEEN_KEY, rid_s, str(now_ts))
                pipe.hset(
                    _meta_key(rid_s),
                    mapping={
                        "rider_id": rid_s,
                        "lat": str(rlat),
                        "lng": str(rlng),
                        "recorded_at": now.isoformat(),
                        "last_seen_ts": str(now_ts),
                    },
                )
            pipe.execute()
            summary["redis_geo_seeded"] = len(available_geo_points)
        except Exception:
            summary["redis_geo_seeded"] = 0

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Idempotently seed Tomato Live evaluator demo accounts and sample data."
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Remove demo-prefixed orders/conversations before re-seeding (never touches non-demo data).",
    )
    parser.add_argument(
        "--confirm-production",
        action="store_true",
        help="Explicitly allow additive idempotent seeding in ENVIRONMENT=production.",
    )
    parser.add_argument(
        "--confirm-production-reset",
        action="store_true",
        help="Explicitly allow --reset of demo-prefixed orders in ENVIRONMENT=production.",
    )
    parser.add_argument(
        "--skip-redis",
        action="store_true",
        help="Skip best-effort Redis GEO seeding for available demo riders.",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    _guard_environment(
        settings,
        args.confirm_production,
        is_reset=args.reset,
        confirm_production_reset=args.confirm_production_reset,
    )

    engine = create_db_engine(settings)
    redis_client: Redis | None = None
    if not args.skip_redis:
        try:
            candidate = init_redis(settings)
            candidate.ping()
            redis_client = candidate
        except Exception:
            redis_client = None

    try:
        with Session(engine) as db:
            if args.reset:
                reset_summary = reset_demo_orders(
                    db,
                    settings=settings,
                    confirm_production=args.confirm_production,
                    confirm_production_reset=args.confirm_production_reset,
                )
                print(
                    "Demo order reset complete: "
                    f"orders_deleted={reset_summary['orders_deleted']} "
                    f"conversations_deleted={reset_summary['conversations_deleted']} "
                    f"outbox_deleted={reset_summary['outbox_deleted']}"
                )

            result = seed_demo(
                db,
                settings=settings,
                redis_client=redis_client,
                confirm_production=args.confirm_production,
            )
            print(
                "Demo seed complete: "
                f"users_created={result['users_created']} "
                f"users_existing={result['users_existing']} "
                f"restaurants_created={result['restaurants_created']} "
                f"menu_items_created={result['menu_items_created']} "
                f"riders_created={result['riders_created']} "
                f"orders_created={result['orders_created']} "
                f"orders_existing={result['orders_existing']} "
                f"payments_created={result['payments_created']} "
                f"offers_created={result['offers_created']} "
                f"outbox_events_created={result['outbox_events_created']} "
                f"support_conversations_created={result['support_conversations_created']} "
                f"redis_geo_seeded={result['redis_geo_seeded']}"
            )
            if redis_client is None and not args.skip_redis:
                print("NOTE: Redis was unreachable; skipped GEO seeding for demo riders.")
            print(f"NOTE: {result['dispatch_worker_note']}")
    finally:
        engine.dispose()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
