"""Initial Tomato Live schema (13 domain tables and PostgreSQL enums).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-25 14:40:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _enum_type(name: str, *values: str) -> postgresql.ENUM:
    """Create a reusable PostgreSQL enum descriptor without auto-DDL side effects."""
    return postgresql.ENUM(*values, name=name, create_type=False)


def _create_enums(bind: sa.Connection) -> None:
    if bind.dialect.name != "postgresql":
        return
    enum_defs = [
        ("user_role_enum", ("customer", "restaurant", "rider", "admin")),
        ("account_status_enum", ("active", "inactive", "suspended")),
        ("restaurant_operating_status_enum", ("open", "closed", "paused")),
        ("vehicle_type_enum", ("bicycle", "scooter", "motorcycle", "car")),
        ("rider_availability_enum", ("available", "busy", "offline")),
        (
            "order_status_enum",
            (
                "pending",
                "confirmed",
                "preparing",
                "ready_for_pickup",
                "assigned",
                "picked_up",
                "in_transit",
                "delivered",
                "cancelled",
            ),
        ),
        ("payment_status_enum", ("pending", "successful", "failed", "refunded")),
        (
            "dispatch_offer_status_enum",
            ("pending", "accepted", "rejected", "expired", "cancelled"),
        ),
        ("webhook_processing_status_enum", ("pending", "processed", "failed", "ignored")),
        ("conversation_status_enum", ("open", "resolved", "closed")),
    ]
    for name, values in enum_defs:
        postgresql.ENUM(*values, name=name).create(bind, checkfirst=True)


def _drop_enums(bind: sa.Connection) -> None:
    if bind.dialect.name != "postgresql":
        return
    for name in (
        "conversation_status_enum",
        "webhook_processing_status_enum",
        "dispatch_offer_status_enum",
        "payment_status_enum",
        "order_status_enum",
        "rider_availability_enum",
        "vehicle_type_enum",
        "restaurant_operating_status_enum",
        "account_status_enum",
        "user_role_enum",
    ):
        postgresql.ENUM(name=name).drop(bind, checkfirst=True)


def upgrade() -> None:
    bind = op.get_bind()
    _create_enums(bind)

    json_type = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

    # 1. users
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("full_name", sa.String(length=150), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("phone_number", sa.String(length=20), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column(
            "role",
            _enum_type("user_role_enum", "customer", "restaurant", "rider", "admin"),
            nullable=False,
        ),
        sa.Column(
            "account_status",
            _enum_type("account_status_enum", "active", "inactive", "suspended"),
            server_default="active",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
    )
    op.create_index(op.f("ix_users_email"), "users", ["email"], unique=True)
    op.create_index(op.f("ix_users_role"), "users", ["role"], unique=False)
    op.create_index(op.f("ix_users_account_status"), "users", ["account_status"], unique=False)

    # 2. webhook_events
    op.create_table(
        "webhook_events",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("provider_event_id", sa.String(length=160), nullable=False),
        sa.Column("event_type", sa.String(length=120), nullable=False),
        sa.Column(
            "processing_status",
            _enum_type(
                "webhook_processing_status_enum",
                "pending",
                "processed",
                "failed",
                "ignored",
            ),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("payload", json_type, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "processed_at IS NULL OR processed_at >= created_at",
            name=op.f("ck_webhook_events_processed_after_created"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_webhook_events")),
    )
    op.create_index(
        op.f("ix_webhook_events_provider_event_id"),
        "webhook_events",
        ["provider_event_id"],
        unique=True,
    )
    op.create_index(op.f("ix_webhook_events_event_type"), "webhook_events", ["event_type"], unique=False)
    op.create_index(
        op.f("ix_webhook_events_processing_status"),
        "webhook_events",
        ["processing_status"],
        unique=False,
    )
    op.create_index(op.f("ix_webhook_events_created_at"), "webhook_events", ["created_at"], unique=False)

    # 3. restaurants
    op.create_table(
        "restaurants",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=180), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("latitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("longitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column(
            "operating_status",
            _enum_type("restaurant_operating_status_enum", "open", "closed", "paused"),
            server_default="closed",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "latitude >= -90 AND latitude <= 90",
            name=op.f("ck_restaurants_latitude_range"),
        ),
        sa.CheckConstraint(
            "longitude >= -180 AND longitude <= 180",
            name=op.f("ck_restaurants_longitude_range"),
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name=op.f("fk_restaurants_owner_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_restaurants")),
    )
    op.create_index(op.f("ix_restaurants_owner_user_id"), "restaurants", ["owner_user_id"], unique=False)
    op.create_index(
        op.f("ix_restaurants_operating_status"),
        "restaurants",
        ["operating_status"],
        unique=False,
    )

    # 4. rider_profiles
    op.create_table(
        "rider_profiles",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "vehicle_type",
            _enum_type("vehicle_type_enum", "bicycle", "scooter", "motorcycle", "car"),
            nullable=False,
        ),
        sa.Column(
            "availability_status",
            _enum_type("rider_availability_enum", "available", "busy", "offline"),
            server_default="offline",
            nullable=False,
        ),
        sa.Column("max_order_capacity", sa.Integer(), server_default="1", nullable=False),
        sa.Column("current_active_order_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "max_order_capacity >= 1",
            name=op.f("ck_rider_profiles_max_capacity_positive"),
        ),
        sa.CheckConstraint(
            "current_active_order_count >= 0",
            name=op.f("ck_rider_profiles_active_orders_non_negative"),
        ),
        sa.CheckConstraint(
            "current_active_order_count <= max_order_capacity",
            name=op.f("ck_rider_profiles_active_orders_within_capacity"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_rider_profiles_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rider_profiles")),
    )
    op.create_index(op.f("ix_rider_profiles_user_id"), "rider_profiles", ["user_id"], unique=True)
    op.create_index(
        op.f("ix_rider_profiles_availability_status"),
        "rider_profiles",
        ["availability_status"],
        unique=False,
    )

    # 5. idempotency_records
    op.create_table(
        "idempotency_records",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=128), nullable=False),
        sa.Column("stored_response", json_type, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_idempotency_records_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_idempotency_records")),
        sa.UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_idempotency_records_user_id_idempotency_key",
        ),
    )
    op.create_index(
        op.f("ix_idempotency_records_user_id"), "idempotency_records", ["user_id"], unique=False
    )
    op.create_index(
        op.f("ix_idempotency_records_created_at"), "idempotency_records", ["created_at"], unique=False
    )

    # 6. menu_items
    op.create_table(
        "menu_items",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("restaurant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("price", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("is_available", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("price > 0", name=op.f("ck_menu_items_price_positive")),
        sa.ForeignKeyConstraint(
            ["restaurant_id"],
            ["restaurants.id"],
            name=op.f("fk_menu_items_restaurant_id_restaurants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_menu_items")),
    )
    op.create_index(op.f("ix_menu_items_restaurant_id"), "menu_items", ["restaurant_id"], unique=False)
    op.create_index(op.f("ix_menu_items_is_available"), "menu_items", ["is_available"], unique=False)
    op.create_index(
        "ix_menu_items_restaurant_available",
        "menu_items",
        ["restaurant_id", "is_available"],
        unique=False,
    )

    # 7. orders
    op.create_table(
        "orders",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("customer_user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("restaurant_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("assigned_rider_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column(
            "order_status",
            _enum_type(
                "order_status_enum",
                "pending",
                "confirmed",
                "preparing",
                "ready_for_pickup",
                "assigned",
                "picked_up",
                "in_transit",
                "delivered",
                "cancelled",
            ),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("subtotal", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "delivery_fee",
            sa.Numeric(precision=10, scale=2),
            server_default="0.00",
            nullable=False,
        ),
        sa.Column("total", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("delivery_address", sa.Text(), nullable=False),
        sa.Column("delivery_latitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("delivery_longitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("subtotal >= 0", name=op.f("ck_orders_subtotal_non_negative")),
        sa.CheckConstraint("delivery_fee >= 0", name=op.f("ck_orders_delivery_fee_non_negative")),
        sa.CheckConstraint("total >= 0", name=op.f("ck_orders_total_non_negative")),
        sa.CheckConstraint(
            "total = subtotal + delivery_fee", name=op.f("ck_orders_total_matches_sum")
        ),
        sa.CheckConstraint(
            "delivery_latitude >= -90 AND delivery_latitude <= 90",
            name=op.f("ck_orders_delivery_latitude_range"),
        ),
        sa.CheckConstraint(
            "delivery_longitude >= -180 AND delivery_longitude <= 180",
            name=op.f("ck_orders_delivery_longitude_range"),
        ),
        sa.ForeignKeyConstraint(
            ["assigned_rider_id"],
            ["rider_profiles.id"],
            name=op.f("fk_orders_assigned_rider_id_rider_profiles"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["customer_user_id"],
            ["users.id"],
            name=op.f("fk_orders_customer_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["restaurant_id"],
            ["restaurants.id"],
            name=op.f("fk_orders_restaurant_id_restaurants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_orders")),
        sa.UniqueConstraint(
            "customer_user_id",
            "idempotency_key",
            name="uq_orders_customer_user_id_idempotency_key",
        ),
    )
    op.create_index(op.f("ix_orders_customer_user_id"), "orders", ["customer_user_id"], unique=False)
    op.create_index(op.f("ix_orders_restaurant_id"), "orders", ["restaurant_id"], unique=False)
    op.create_index(
        op.f("ix_orders_assigned_rider_id"), "orders", ["assigned_rider_id"], unique=False
    )
    op.create_index(op.f("ix_orders_order_status"), "orders", ["order_status"], unique=False)
    op.create_index(
        "ix_orders_status_created_at", "orders", ["order_status", "created_at"], unique=False
    )
    op.create_index(
        "ix_orders_restaurant_status", "orders", ["restaurant_id", "order_status"], unique=False
    )
    op.create_index(
        "ix_orders_customer_created_at",
        "orders",
        ["customer_user_id", "created_at"],
        unique=False,
    )

    # 8. rider_locations
    op.create_table(
        "rider_locations",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("rider_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("latitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("longitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "latitude >= -90 AND latitude <= 90",
            name=op.f("ck_rider_locations_latitude_range"),
        ),
        sa.CheckConstraint(
            "longitude >= -180 AND longitude <= 180",
            name=op.f("ck_rider_locations_longitude_range"),
        ),
        sa.ForeignKeyConstraint(
            ["rider_id"],
            ["rider_profiles.id"],
            name=op.f("fk_rider_locations_rider_id_rider_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rider_locations")),
    )
    op.create_index(op.f("ix_rider_locations_rider_id"), "rider_locations", ["rider_id"], unique=False)
    op.create_index(
        op.f("ix_rider_locations_recorded_at"), "rider_locations", ["recorded_at"], unique=False
    )
    op.create_index(
        "ix_rider_locations_rider_recorded_at",
        "rider_locations",
        ["rider_id", "recorded_at"],
        unique=False,
    )

    # 9. order_items
    op.create_table(
        "order_items",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("order_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("menu_item_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("item_subtotal", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_order_items_quantity_positive")),
        sa.CheckConstraint("unit_price > 0", name=op.f("ck_order_items_unit_price_positive")),
        sa.CheckConstraint(
            "item_subtotal > 0", name=op.f("ck_order_items_item_subtotal_positive")
        ),
        sa.CheckConstraint(
            "item_subtotal = unit_price * quantity",
            name=op.f("ck_order_items_item_subtotal_matches_product"),
        ),
        sa.ForeignKeyConstraint(
            ["menu_item_id"],
            ["menu_items.id"],
            name=op.f("fk_order_items_menu_item_id_menu_items"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("fk_order_items_order_id_orders"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_items")),
    )
    op.create_index(op.f("ix_order_items_order_id"), "order_items", ["order_id"], unique=False)
    op.create_index(
        op.f("ix_order_items_menu_item_id"), "order_items", ["menu_item_id"], unique=False
    )

    # 10. payments
    op.create_table(
        "payments",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("order_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("payment_provider", sa.String(length=64), nullable=False),
        sa.Column("provider_transaction_id", sa.String(length=160), nullable=True),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "payment_status",
            _enum_type("payment_status_enum", "pending", "successful", "failed", "refunded"),
            server_default="pending",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_payments_amount_positive")),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("fk_payments_order_id_orders"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
    )
    op.create_index(op.f("ix_payments_order_id"), "payments", ["order_id"], unique=False)
    op.create_index(
        op.f("ix_payments_provider_transaction_id"),
        "payments",
        ["provider_transaction_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_payments_payment_status"), "payments", ["payment_status"], unique=False
    )

    # 11. order_status_history
    op.create_table(
        "order_status_history",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("order_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "previous_status",
            _enum_type(
                "order_status_enum",
                "pending",
                "confirmed",
                "preparing",
                "ready_for_pickup",
                "assigned",
                "picked_up",
                "in_transit",
                "delivered",
                "cancelled",
            ),
            nullable=True,
        ),
        sa.Column(
            "new_status",
            _enum_type(
                "order_status_enum",
                "pending",
                "confirmed",
                "preparing",
                "ready_for_pickup",
                "assigned",
                "picked_up",
                "in_transit",
                "delivered",
                "cancelled",
            ),
            nullable=False,
        ),
        sa.Column("changed_by_user_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["changed_by_user_id"],
            ["users.id"],
            name=op.f("fk_order_status_history_changed_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("fk_order_status_history_order_id_orders"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_status_history")),
    )
    op.create_index(
        op.f("ix_order_status_history_order_id"),
        "order_status_history",
        ["order_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_order_status_history_new_status"),
        "order_status_history",
        ["new_status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_order_status_history_changed_by_user_id"),
        "order_status_history",
        ["changed_by_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_order_status_history_created_at"),
        "order_status_history",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_order_status_history_order_created_at",
        "order_status_history",
        ["order_id", "created_at"],
        unique=False,
    )

    # 12. dispatch_offers
    op.create_table(
        "dispatch_offers",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("order_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("rider_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "offer_status",
            _enum_type(
                "dispatch_offer_status_enum",
                "pending",
                "accepted",
                "rejected",
                "expired",
                "cancelled",
            ),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "accepted_at IS NULL OR accepted_at >= created_at",
            name=op.f("ck_dispatch_offers_accepted_after_created"),
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("fk_dispatch_offers_order_id_orders"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["rider_id"],
            ["rider_profiles.id"],
            name=op.f("fk_dispatch_offers_rider_id_rider_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dispatch_offers")),
    )
    op.create_index(op.f("ix_dispatch_offers_order_id"), "dispatch_offers", ["order_id"], unique=False)
    op.create_index(op.f("ix_dispatch_offers_rider_id"), "dispatch_offers", ["rider_id"], unique=False)
    op.create_index(
        op.f("ix_dispatch_offers_offer_status"), "dispatch_offers", ["offer_status"], unique=False
    )
    op.create_index(
        op.f("ix_dispatch_offers_expires_at"), "dispatch_offers", ["expires_at"], unique=False
    )
    op.create_index(
        op.f("ix_dispatch_offers_created_at"), "dispatch_offers", ["created_at"], unique=False
    )
    op.create_index(
        "ix_dispatch_offers_order_status",
        "dispatch_offers",
        ["order_id", "offer_status"],
        unique=False,
    )
    op.create_index(
        "ix_dispatch_offers_rider_status",
        "dispatch_offers",
        ["rider_id", "offer_status"],
        unique=False,
    )

    # 13. support_conversations
    op.create_table(
        "support_conversations",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("customer_user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("order_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column(
            "conversation_status",
            _enum_type("conversation_status_enum", "open", "resolved", "closed"),
            server_default="open",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["customer_user_id"],
            ["users.id"],
            name=op.f("fk_support_conversations_customer_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("fk_support_conversations_order_id_orders"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_conversations")),
    )
    op.create_index(
        op.f("ix_support_conversations_customer_user_id"),
        "support_conversations",
        ["customer_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_conversations_order_id"),
        "support_conversations",
        ["order_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_conversations_conversation_status"),
        "support_conversations",
        ["conversation_status"],
        unique=False,
    )
    op.create_index(
        "ix_support_conversations_customer_status",
        "support_conversations",
        ["customer_user_id", "conversation_status"],
        unique=False,
    )


def downgrade() -> None:
    bind = op.get_bind()

    op.drop_table("support_conversations")
    op.drop_table("dispatch_offers")
    op.drop_table("order_status_history")
    op.drop_table("payments")
    op.drop_table("order_items")
    op.drop_table("rider_locations")
    op.drop_table("orders")
    op.drop_table("menu_items")
    op.drop_table("idempotency_records")
    op.drop_table("rider_profiles")
    op.drop_table("restaurants")
    op.drop_table("webhook_events")
    op.drop_table("users")

    _drop_enums(bind)
