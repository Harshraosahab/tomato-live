"""Official order lifecycle tests: PLACED -> ACCEPTED -> READY -> PICKED_UP -> DELIVERED."""

import uuid
from collections.abc import Generator
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config.settings import Settings
from app.core.security import create_access_token, hash_password
from app.database.session import get_db
from app.main import create_app
from app.models import (
    AccountStatus,
    Base,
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


@pytest.fixture
def lifecycle_env() -> Generator[dict, None, None]:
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
    settings = Settings(
        APP_NAME="Tomato Live",
        ENVIRONMENT="test",
        DEBUG=False,
        DATABASE_URL="sqlite:///:memory:",
        REDIS_URL="redis://localhost:6379/15",
        JWT_SECRET_KEY="lifecycle-test-only-jwt-secret-key-with-sufficient-entropy",
        JWT_ALGORITHM="HS256",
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
            full_name="Lifecycle Customer",
            email="lc.cust@example.com",
            phone_number="+919200000001",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
        )
        owner = User(
            full_name="Lifecycle Owner",
            email="lc.owner@example.com",
            phone_number="+919200000002",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RESTAURANT,
            account_status=AccountStatus.ACTIVE,
        )
        assigned_user = User(
            full_name="Assigned Rider",
            email="lc.r1@example.com",
            phone_number="+919200000011",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        other_user = User(
            full_name="Other Rider",
            email="lc.r2@example.com",
            phone_number="+919200000012",
            password_hash=hash_password("Pass1234!"),
            role=UserRole.RIDER,
            account_status=AccountStatus.ACTIVE,
        )
        db.add_all([customer, owner, assigned_user, other_user])
        db.flush()

        restaurant = Restaurant(
            owner_user_id=owner.id,
            name="Lifecycle Bistro",
            description="Test kitchen",
            address="10 MG Road",
            latitude=Decimal("12.971600"),
            longitude=Decimal("77.594600"),
            operating_status=RestaurantOperatingStatus.OPEN,
        )
        assigned_profile = RiderProfile(
            user_id=assigned_user.id,
            vehicle_type=VehicleType.SCOOTER,
            availability_status=RiderAvailability.BUSY,
            max_order_capacity=1,
            current_active_order_count=1,
        )
        other_profile = RiderProfile(
            user_id=other_user.id,
            vehicle_type=VehicleType.MOTORCYCLE,
            availability_status=RiderAvailability.AVAILABLE,
        )
        db.add_all([restaurant, assigned_profile, other_profile])
        db.flush()

        order = Order(
            customer_user_id=customer.id,
            restaurant_id=restaurant.id,
            assigned_rider_id=assigned_profile.id,
            order_status=OrderStatus.ASSIGNED,
            subtotal=Decimal("300.00"),
            delivery_fee=Decimal("40.00"),
            total=Decimal("340.00"),
            delivery_address="45 Indiranagar",
            delivery_latitude=Decimal("12.978400"),
            delivery_longitude=Decimal("77.640800"),
            idempotency_key="lc-order-1",
        )
        unassigned_order = Order(
            customer_user_id=customer.id,
            restaurant_id=restaurant.id,
            assigned_rider_id=None,
            order_status=OrderStatus.READY_FOR_PICKUP,
            subtotal=Decimal("200.00"),
            delivery_fee=Decimal("40.00"),
            total=Decimal("240.00"),
            delivery_address="46 Indiranagar",
            delivery_latitude=Decimal("12.978500"),
            delivery_longitude=Decimal("77.640900"),
            idempotency_key="lc-order-2",
        )
        db.add_all([order, unassigned_order])
        db.flush()

        db.add_all(
            [
                Payment(
                    order_id=order.id,
                    payment_provider="sandbox",
                    provider_transaction_id=f"tx_{order.id}",
                    amount=Decimal("340.00"),
                    payment_status=PaymentStatus.SUCCESSFUL,
                ),
                Payment(
                    order_id=unassigned_order.id,
                    payment_provider="sandbox",
                    provider_transaction_id=f"tx_{unassigned_order.id}",
                    amount=Decimal("240.00"),
                    payment_status=PaymentStatus.SUCCESSFUL,
                ),
            ]
        )
        db.commit()

        tokens = {
            "customer": create_access_token(customer.id, customer.role, settings)[0],
            "owner": create_access_token(owner.id, owner.role, settings)[0],
            "r1": create_access_token(assigned_user.id, assigned_user.role, settings)[0],
            "r2": create_access_token(other_user.id, other_user.role, settings)[0],
        }
        ids = {
            "order": order.id,
            "unassigned_order": unassigned_order.id,
            "r1_user": assigned_user.id,
            "r1_profile": assigned_profile.id,
            "r2_profile": other_profile.id,
        }

    with TestClient(app, raise_server_exceptions=False) as client:
        yield {"client": client, "tokens": tokens, "ids": ids, "sf": sf}

    engine.dispose()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_assigned_rider_pickup_and_delivery_full_lifecycle(lifecycle_env: dict) -> None:
    """Scenarios 1, 2, 9, 10: assigned rider transitions picked_up -> delivered with history & external statuses."""
    client, tokens, ids, sf = (
        lifecycle_env["client"],
        lifecycle_env["tokens"],
        lifecycle_env["ids"],
        lifecycle_env["sf"],
    )

    # 1. Pickup succeeds and returns official external_status = PICKED_UP
    pickup = client.post(
        f"/api/orders/{ids['order']}/status",
        json={"status": "picked_up"},
        headers=_auth(tokens["r1"]),
    )
    assert pickup.status_code == 200
    assert pickup.json()["status"] == "picked_up"
    assert pickup.json()["external_status"] == "PICKED_UP"

    # Repeated pickup returns 409 without duplicate history entry
    dup_pickup = client.post(
        f"/api/orders/{ids['order']}/status",
        json={"status": "picked_up"},
        headers=_auth(tokens["r1"]),
    )
    assert dup_pickup.status_code == 409

    # 2. Deliver succeeds and returns official external_status = DELIVERED
    delivered = client.post(
        f"/api/orders/{ids['order']}/status",
        json={"status": "delivered"},
        headers=_auth(tokens["r1"]),
    )
    assert delivered.status_code == 200
    assert delivered.json()["status"] == "delivered"
    assert delivered.json()["external_status"] == "DELIVERED"

    # Repeated delivery returns 409 without duplicate history entry or double decrement
    dup_deliver = client.post(
        f"/api/orders/{ids['order']}/status",
        json={"status": "delivered"},
        headers=_auth(tokens["r1"]),
    )
    assert dup_deliver.status_code == 409

    with sf() as db:
        entries = db.scalars(
            select(OrderStatusHistory)
            .where(OrderStatusHistory.order_id == ids["order"])
            .order_by(OrderStatusHistory.created_at.asc())
        ).all()
        assert [
            (e.previous_status, e.new_status, e.changed_by_user_id) for e in entries
        ] == [
            (OrderStatus.ASSIGNED, OrderStatus.PICKED_UP, ids["r1_user"]),
            (OrderStatus.PICKED_UP, OrderStatus.DELIVERED, ids["r1_user"]),
        ]
        assert all(e.created_at is not None for e in entries)

        rider = db.get(RiderProfile, ids["r1_profile"])
        assert rider.current_active_order_count == 0
        assert rider.availability_status == RiderAvailability.AVAILABLE


def test_different_rider_cannot_pickup_or_deliver(lifecycle_env: dict) -> None:
    """Scenarios 3 & 4: unrelated rider gets 403 on both pickup and delivery."""
    client, tokens, ids = lifecycle_env["client"], lifecycle_env["tokens"], lifecycle_env["ids"]

    r_pick = client.post(
        f"/api/orders/{ids['order']}/status",
        json={"status": "picked_up"},
        headers=_auth(tokens["r2"]),
    )
    assert r_pick.status_code == 403

    # Advance to picked_up by the assigned rider
    assert (
        client.post(
            f"/api/orders/{ids['order']}/status",
            json={"status": "picked_up"},
            headers=_auth(tokens["r1"]),
        ).status_code
        == 200
    )

    r_del = client.post(
        f"/api/orders/{ids['order']}/status",
        json={"status": "delivered"},
        headers=_auth(tokens["r2"]),
    )
    assert r_del.status_code == 403


def test_delivery_before_pickup_and_pickup_before_assignment_return_409(lifecycle_env: dict) -> None:
    """Scenarios 5 & 6: invalid transition order returns HTTP 409 Conflict."""
    client, tokens, ids = lifecycle_env["client"], lifecycle_env["tokens"], lifecycle_env["ids"]

    # Delivery before pickup (currently ASSIGNED) -> 409
    early_del = client.post(
        f"/api/orders/{ids['order']}/status",
        json={"status": "delivered"},
        headers=_auth(tokens["r1"]),
    )
    assert early_del.status_code == 409

    # Pickup before assignment (currently READY_FOR_PICKUP, assigned_rider_id=None) -> 409
    early_pick = client.post(
        f"/api/orders/{ids['unassigned_order']}/status",
        json={"status": "picked_up"},
        headers=_auth(tokens["r2"]),
    )
    assert early_pick.status_code == 409


def test_customer_and_restaurant_cannot_perform_rider_transitions(lifecycle_env: dict) -> None:
    """Scenarios 7 & 8: customer and restaurant get 403 on rider pickup/delivery transitions."""
    client, tokens, ids = lifecycle_env["client"], lifecycle_env["tokens"], lifecycle_env["ids"]

    for role_key in ("customer", "owner"):
        r_pick = client.post(
            f"/api/orders/{ids['order']}/status",
            json={"status": "picked_up"},
            headers=_auth(tokens[role_key]),
        )
        assert r_pick.status_code == 403

        r_del = client.post(
            f"/api/orders/{ids['order']}/status",
            json={"status": "delivered"},
            headers=_auth(tokens[role_key]),
        )
        assert r_del.status_code == 403
