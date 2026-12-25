"""Comprehensive tests for Tomato Live SQLAlchemy 2.0 models, constraints, enums, and schemas."""

from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import Numeric, create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.models import (
    AccountStatus,
    Base,
    ConversationStatus,
    DispatchOffer,
    DispatchOfferStatus,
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
    SupportConversation,
    User,
    UserRole,
    VehicleType,
    WebhookEvent,
    WebhookProcessingStatus,
)
from app.schemas import (
    DispatchOfferResponse,
    IdempotencyRecordResponse,
    MenuItemResponse,
    OrderItemResponse,
    OrderResponse,
    OrderStatusHistoryResponse,
    PaymentResponse,
    RestaurantResponse,
    RiderLocationResponse,
    RiderProfileResponse,
    SupportConversationResponse,
    UserCreate,
    UserResponse,
    WebhookEventResponse,
)


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Provide an isolated SQLite in-memory database with FK enforcement enabled."""
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fks(dbapi_conn, _connection_record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


def _make_user(email: str, role: UserRole = UserRole.CUSTOMER) -> User:
    return User(
        full_name="Test User",
        email=email,
        phone_number="+919876543210",
        password_hash="hashed_secret_not_plaintext",
        role=role,
        account_status=AccountStatus.ACTIVE,
    )


def _make_restaurant(owner: User, name: str = "Tomato Kitchen") -> Restaurant:
    return Restaurant(
        owner=owner,
        name=name,
        description="Fresh kitchen",
        address="123 MG Road, Bengaluru",
        latitude=Decimal("12.971599"),
        longitude=Decimal("77.594566"),
        operating_status=RestaurantOperatingStatus.OPEN,
    )


def _make_rider(user: User, max_capacity: int = 2, active_count: int = 0) -> RiderProfile:
    return RiderProfile(
        user=user,
        vehicle_type=VehicleType.SCOOTER,
        availability_status=RiderAvailability.AVAILABLE,
        max_order_capacity=max_capacity,
        current_active_order_count=active_count,
    )


def _make_menu_item(restaurant: Restaurant, price: Decimal = Decimal("249.50")) -> MenuItem:
    return MenuItem(
        restaurant=restaurant,
        name="Margherita Pizza",
        description="Classic basil and tomato",
        price=price,
        is_available=True,
    )


def _make_order(
    customer: User,
    restaurant: Restaurant,
    *,
    subtotal: Decimal = Decimal("499.00"),
    delivery_fee: Decimal = Decimal("40.00"),
    total: Decimal = Decimal("539.00"),
    rider: RiderProfile | None = None,
    idempotency_key: str = "idem-order-1",
) -> Order:
    return Order(
        customer=customer,
        restaurant=restaurant,
        assigned_rider=rider,
        order_status=OrderStatus.PENDING,
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        total=total,
        delivery_address="45 Indiranagar, Bengaluru",
        delivery_latitude=Decimal("12.978369"),
        delivery_longitude=Decimal("77.640836"),
        idempotency_key=idempotency_key,
    )


# ---------------------------------------------------------------------------
# Enum & Metadata tests
# ---------------------------------------------------------------------------

def test_all_13_tables_registered_on_base_metadata() -> None:
    expected = {
        "users",
        "restaurants",
        "rider_profiles",
        "menu_items",
        "orders",
        "order_items",
        "payments",
        "order_status_history",
        "rider_locations",
        "dispatch_offers",
        "dispatch_outbox_events",
        "idempotency_records",
        "webhook_events",
        "support_conversations",
        "support_messages",
        "dispatch_batches",
        "dispatch_batch_orders",
    }
    assert set(Base.metadata.tables.keys()) == expected


def test_enum_canonical_values() -> None:
    assert [e.value for e in UserRole] == ["customer", "restaurant", "rider", "admin"]
    assert [e.value for e in OrderStatus] == [
        "pending",
        "confirmed",
        "preparing",
        "ready_for_pickup",
        "assigned",
        "picked_up",
        "in_transit",
        "delivered",
        "cancelled",
    ]
    assert [e.value for e in PaymentStatus] == ["pending", "successful", "failed", "refunded"]
    assert [e.value for e in RiderAvailability] == ["available", "busy", "offline"]
    assert [e.value for e in DispatchOfferStatus] == [
        "pending",
        "accepted",
        "rejected",
        "expired",
        "cancelled",
    ]


def test_monetary_columns_use_numeric_not_float() -> None:
    assert isinstance(MenuItem.__table__.c.price.type, Numeric)
    assert isinstance(Order.__table__.c.subtotal.type, Numeric)
    assert isinstance(Order.__table__.c.delivery_fee.type, Numeric)
    assert isinstance(Order.__table__.c.total.type, Numeric)
    assert isinstance(OrderItem.__table__.c.unit_price.type, Numeric)
    assert isinstance(OrderItem.__table__.c.item_subtotal.type, Numeric)
    assert isinstance(Payment.__table__.c.amount.type, Numeric)


# ---------------------------------------------------------------------------
# Creation, Relationships, Decimal Precision, Timestamps, and ORM Schemas
# ---------------------------------------------------------------------------

def test_full_domain_graph_creation_relationships_and_schemas(db_session: Session) -> None:
    customer = _make_user("customer@example.com", UserRole.CUSTOMER)
    owner = _make_user("owner@example.com", UserRole.RESTAURANT)
    rider_user = _make_user("rider@example.com", UserRole.RIDER)
    db_session.add_all([customer, owner, rider_user])
    db_session.flush()

    restaurant = _make_restaurant(owner)
    rider = _make_rider(rider_user, max_capacity=3, active_count=1)
    db_session.add_all([restaurant, rider])
    db_session.flush()

    menu_item = _make_menu_item(restaurant, Decimal("199.95"))
    db_session.add(menu_item)
    db_session.flush()

    order = _make_order(
        customer,
        restaurant,
        subtotal=Decimal("399.90"),
        delivery_fee=Decimal("25.10"),
        total=Decimal("425.00"),
        rider=rider,
    )
    db_session.add(order)
    db_session.flush()

    order_item = OrderItem(
        order=order,
        menu_item=menu_item,
        quantity=2,
        unit_price=Decimal("199.95"),
        item_subtotal=Decimal("399.90"),
    )
    payment = Payment(
        order=order,
        payment_provider="razorpay",
        provider_transaction_id="txn_abc_001",
        amount=Decimal("425.00"),
        payment_status=PaymentStatus.SUCCESSFUL,
    )
    history = OrderStatusHistory(
        order=order,
        previous_status=None,
        new_status=OrderStatus.PENDING,
        changed_by=customer,
    )
    location = RiderLocation(
        rider=rider,
        latitude=Decimal("12.971600"),
        longitude=Decimal("77.594600"),
    )
    now = datetime.now(timezone.utc)
    offer = DispatchOffer(
        order=order,
        rider=rider,
        offer_status=DispatchOfferStatus.ACCEPTED,
        created_at=now,
        expires_at=now + timedelta(seconds=60),
        accepted_at=now + timedelta(seconds=15),
    )
    idem = IdempotencyRecord(
        idempotency_key="idem-order-1",
        user=customer,
        request_fingerprint="sha256:deadbeef",
        stored_response={"status": "created"},
    )
    webhook = WebhookEvent(
        provider_event_id="evt_001",
        event_type="payment.captured",
        processing_status=WebhookProcessingStatus.PROCESSED,
        payload={"amount": 42500},
        created_at=now,
        processed_at=now + timedelta(seconds=2),
    )
    convo = SupportConversation(
        customer=customer,
        order=order,
        conversation_status=ConversationStatus.OPEN,
    )
    db_session.add_all([order_item, payment, history, location, offer, idem, webhook, convo])
    db_session.commit()

    # Verify relationships
    assert owner.restaurants == [restaurant]
    assert rider_user.rider_profile == rider
    assert customer.orders == [order]
    assert order.items == [order_item]
    assert order.payments == [payment]
    assert order.status_history == [history]
    assert order.dispatch_offers == [offer]
    assert order.support_conversations == [convo]
    assert rider.locations == [location]
    assert rider.assigned_orders == [order]

    # Verify exact Decimal preservation
    assert order.total == Decimal("425.00")
    assert order_item.item_subtotal == Decimal("399.90")
    assert isinstance(payment.amount, Decimal)

    # Verify timestamps populated
    assert customer.created_at is not None
    assert customer.updated_at is not None
    assert location.recorded_at is not None

    # Verify ORM-compatible Pydantic v2 schemas serialize cleanly (and omit password_hash)
    user_dto = UserResponse.model_validate(customer)
    assert "password_hash" not in user_dto.model_dump()
    assert RestaurantResponse.model_validate(restaurant).name == "Tomato Kitchen"
    assert MenuItemResponse.model_validate(menu_item).price == Decimal("199.95")
    assert RiderProfileResponse.model_validate(rider).vehicle_type == VehicleType.SCOOTER
    assert RiderLocationResponse.model_validate(location).rider_id == rider.id
    assert OrderResponse.model_validate(order).total == Decimal("425.00")
    assert OrderItemResponse.model_validate(order_item).quantity == 2
    assert OrderStatusHistoryResponse.model_validate(history).new_status == OrderStatus.PENDING
    assert PaymentResponse.model_validate(payment).payment_status == PaymentStatus.SUCCESSFUL
    assert DispatchOfferResponse.model_validate(offer).offer_status == DispatchOfferStatus.ACCEPTED
    assert IdempotencyRecordResponse.model_validate(idem).request_fingerprint == "sha256:deadbeef"
    assert WebhookEventResponse.model_validate(webhook).provider_event_id == "evt_001"
    assert SupportConversationResponse.model_validate(convo).conversation_status == ConversationStatus.OPEN


# ---------------------------------------------------------------------------
# Unique Constraints
# ---------------------------------------------------------------------------

def test_unique_email_constraint(db_session: Session) -> None:
    db_session.add(_make_user("dup@example.com"))
    db_session.commit()

    db_session.add(_make_user("dup@example.com"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_unique_provider_transaction_id_allows_multiple_nulls(db_session: Session) -> None:
    customer = _make_user("pay@example.com")
    owner = _make_user("pay_owner@example.com", UserRole.RESTAURANT)
    db_session.add_all([customer, owner])
    db_session.flush()
    rest = _make_restaurant(owner)
    db_session.add(rest)
    db_session.flush()
    order = _make_order(customer, rest)
    db_session.add(order)
    db_session.flush()

    db_session.add_all([
        Payment(order=order, payment_provider="test", provider_transaction_id=None, amount=Decimal("100.00")),
        Payment(order=order, payment_provider="test", provider_transaction_id=None, amount=Decimal("100.00")),
    ])
    db_session.commit()

    db_session.add(
        Payment(order=order, payment_provider="test", provider_transaction_id="tx_unique", amount=Decimal("100.00"))
    )
    db_session.commit()
    db_session.add(
        Payment(order=order, payment_provider="test", provider_transaction_id="tx_unique", amount=Decimal("100.00"))
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_unique_webhook_provider_event_id(db_session: Session) -> None:
    db_session.add(
        WebhookEvent(provider_event_id="evt_dup", event_type="payment.failed", payload={})
    )
    db_session.commit()

    db_session.add(
        WebhookEvent(provider_event_id="evt_dup", event_type="payment.failed", payload={})
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_idempotency_key_unique_per_user_only(db_session: Session) -> None:
    user_a = _make_user("a@example.com")
    user_b = _make_user("b@example.com")
    db_session.add_all([user_a, user_b])
    db_session.flush()

    # Same key allowed for different users
    db_session.add_all([
        IdempotencyRecord(idempotency_key="shared-key", user=user_a, request_fingerprint="fp1"),
        IdempotencyRecord(idempotency_key="shared-key", user=user_b, request_fingerprint="fp1"),
    ])
    db_session.commit()

    # Duplicate key rejected for the same user
    db_session.add(
        IdempotencyRecord(idempotency_key="shared-key", user=user_a, request_fingerprint="fp2")
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


# ---------------------------------------------------------------------------
# Foreign Key & Check Constraints
# ---------------------------------------------------------------------------

def test_foreign_key_constraint_enforced(db_session: Session) -> None:
    import uuid

    bad_item = MenuItem(
        restaurant_id=uuid.uuid4(),
        name="Orphan Dish",
        price=Decimal("99.00"),
    )
    db_session.add(bad_item)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_check_constraints_menu_price_and_rider_capacity(db_session: Session) -> None:
    owner = _make_user("chk_owner@example.com", UserRole.RESTAURANT)
    rider_user = _make_user("chk_rider@example.com", UserRole.RIDER)
    db_session.add_all([owner, rider_user])
    db_session.flush()

    rest = _make_restaurant(owner)
    db_session.add(rest)
    db_session.flush()

    # Non-positive menu price rejected
    db_session.add(_make_menu_item(rest, Decimal("0.00")))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Active order count exceeding max_order_capacity rejected
    db_session.add(owner)
    db_session.add(rider_user)
    db_session.flush()
    db_session.add(_make_rider(rider_user, max_capacity=1, active_count=2))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_check_constraints_rider_capacity(db_session: Session) -> None:
    rider_user = _make_user("chk_rider@example.com", UserRole.RIDER)
    db_session.add(rider_user)
    db_session.flush()

    db_session.add(_make_rider(rider_user, max_capacity=1, active_count=2))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_check_constraint_order_total_must_match_sum(db_session: Session) -> None:
    customer = _make_user("ord_c@example.com")
    owner = _make_user("ord_o@example.com", UserRole.RESTAURANT)
    db_session.add_all([customer, owner])
    db_session.flush()
    rest = _make_restaurant(owner)
    db_session.add(rest)
    db_session.flush()

    db_session.add(
        _make_order(
            customer,
            rest,
            subtotal=Decimal("200.00"),
            delivery_fee=Decimal("30.00"),
            total=Decimal("999.00"),
            idempotency_key="bad-total",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_check_constraint_order_item_quantity_positive(db_session: Session) -> None:
    customer = _make_user("oi_c@example.com")
    owner = _make_user("oi_o@example.com", UserRole.RESTAURANT)
    db_session.add_all([customer, owner])
    db_session.flush()
    rest = _make_restaurant(owner)
    db_session.add(rest)
    db_session.flush()
    item = _make_menu_item(rest, Decimal("100.00"))
    db_session.add(item)
    db_session.flush()

    good_order = _make_order(
        customer,
        rest,
        subtotal=Decimal("100.00"),
        delivery_fee=Decimal("20.00"),
        total=Decimal("120.00"),
    )
    db_session.add(good_order)
    db_session.flush()
    db_session.add(
        OrderItem(
            order=good_order,
            menu_item=item,
            quantity=0,
            unit_price=Decimal("100.00"),
            item_subtotal=Decimal("0.00"),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_check_constraints_timestamps_and_coordinates(db_session: Session) -> None:
    now = datetime.now(timezone.utc)
    db_session.add(
        WebhookEvent(
            provider_event_id="evt_bad_time",
            event_type="payment.captured",
            payload={},
            created_at=now,
            processed_at=now - timedelta(seconds=10),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    owner = _make_user("coord_owner@example.com", UserRole.RESTAURANT)
    db_session.add(owner)
    db_session.flush()
    db_session.add(
        Restaurant(
            owner=owner,
            name="Invalid Coord Kitchen",
            address="Nowhere",
            latitude=Decimal("120.000000"),
            longitude=Decimal("77.594566"),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_delete_rider_sets_assigned_order_rider_null(db_session: Session) -> None:
    customer = _make_user("del_c@example.com")
    owner = _make_user("del_o@example.com", UserRole.RESTAURANT)
    rider_user = _make_user("del_r@example.com", UserRole.RIDER)
    db_session.add_all([customer, owner, rider_user])
    db_session.flush()
    rest = _make_restaurant(owner)
    rider = _make_rider(rider_user)
    db_session.add_all([rest, rider])
    db_session.flush()
    order = _make_order(customer, rest, rider=rider)
    db_session.add(order)
    db_session.commit()

    order_id = order.id
    db_session.delete(rider)
    db_session.commit()

    refreshed = db_session.get(Order, order_id)
    assert refreshed is not None
    assert refreshed.assigned_rider_id is None


def test_user_create_schema_validates_email() -> None:
    valid = UserCreate(
        full_name="Priya Verma",
        email="PRIYA@Example.COM ",
        phone_number="+919876543210",
        role=UserRole.CUSTOMER,
        password="StrongPassword123",
    )
    assert valid.email == "priya@example.com"

    with pytest.raises(ValidationError):
        UserCreate(
            full_name="Priya Verma",
            email="not-an-email",
            phone_number="+919876543210",
            role=UserRole.CUSTOMER,
            password="StrongPassword123",
        )
