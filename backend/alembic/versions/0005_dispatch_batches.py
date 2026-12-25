"""Add dispatch_batches and dispatch_batch_orders tables for Part 11 smart order batching.

Revision ID: 0005_dispatch_batches
Revises: 0004_support_messages
Create Date: 2026-12-26 01:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_dispatch_batches"
down_revision: str | None = "0004_support_messages"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BATCH_STATUS_VALUES = (
    "created",
    "assigned",
    "pickup_in_progress",
    "in_transit",
    "completed",
    "cancelled",
)


def upgrade() -> None:
    batch_status_enum = sa.Enum(*BATCH_STATUS_VALUES, name="batch_status_enum", native_enum=True)
    op.create_table(
        "dispatch_batches",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "rider_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("rider_profiles.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "batch_status",
            batch_status_enum,
            nullable=False,
            server_default="assigned",
        ),
        sa.Column("max_capacity", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("current_order_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "total_route_distance_km",
            sa.Numeric(precision=10, scale=3),
            nullable=False,
            server_default="0.000",
        ),
        sa.Column("estimated_completion_minutes", sa.Integer(), nullable=True),
        sa.Column("estimated_completion_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("max_capacity >= 2", name="ck_dispatch_batches_max_capacity_at_least_two"),
        sa.CheckConstraint(
            "current_order_count >= 0",
            name="ck_dispatch_batches_current_order_count_non_negative",
        ),
        sa.CheckConstraint(
            "current_order_count <= max_capacity",
            name="ck_dispatch_batches_current_order_count_within_capacity",
        ),
        sa.CheckConstraint(
            "total_route_distance_km >= 0",
            name="ck_dispatch_batches_total_route_distance_non_negative",
        ),
    )
    op.create_index("ix_dispatch_batches_rider_id", "dispatch_batches", ["rider_id"])
    op.create_index("ix_dispatch_batches_batch_status", "dispatch_batches", ["batch_status"])
    op.create_index(
        "ix_dispatch_batches_rider_status",
        "dispatch_batches",
        ["rider_id", "batch_status"],
    )

    op.create_table(
        "dispatch_batch_orders",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "batch_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("dispatch_batches.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "order_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("stop_sequence", sa.Integer(), nullable=False),
        sa.Column("pickup_sequence", sa.Integer(), nullable=False),
        sa.Column("delivery_sequence", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "assigned_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("picked_up_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("batch_id", "order_id", name="uq_dispatch_batch_orders_batch_order"),
        sa.UniqueConstraint(
            "batch_id",
            "stop_sequence",
            name="uq_dispatch_batch_orders_batch_stop_seq",
        ),
        sa.CheckConstraint("stop_sequence >= 1", name="ck_dispatch_batch_orders_stop_sequence_positive"),
        sa.CheckConstraint(
            "pickup_sequence >= 1",
            name="ck_dispatch_batch_orders_pickup_sequence_positive",
        ),
        sa.CheckConstraint(
            "delivery_sequence > pickup_sequence",
            name="ck_dispatch_batch_orders_delivery_after_pickup",
        ),
    )
    op.create_index("ix_dispatch_batch_orders_batch_id", "dispatch_batch_orders", ["batch_id"])
    op.create_index("ix_dispatch_batch_orders_order_id", "dispatch_batch_orders", ["order_id"])
    op.create_index("ix_dispatch_batch_orders_is_active", "dispatch_batch_orders", ["is_active"])
    op.create_index(
        "ix_dispatch_batch_orders_batch_active",
        "dispatch_batch_orders",
        ["batch_id", "is_active"],
    )
    op.create_index(
        "uq_dispatch_batch_orders_one_active_per_order",
        "dispatch_batch_orders",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("is_active = true"),
        sqlite_where=sa.text("is_active = true"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_dispatch_batch_orders_one_active_per_order",
        table_name="dispatch_batch_orders",
    )
    op.drop_index("ix_dispatch_batch_orders_batch_active", table_name="dispatch_batch_orders")
    op.drop_index("ix_dispatch_batch_orders_is_active", table_name="dispatch_batch_orders")
    op.drop_index("ix_dispatch_batch_orders_order_id", table_name="dispatch_batch_orders")
    op.drop_index("ix_dispatch_batch_orders_batch_id", table_name="dispatch_batch_orders")
    op.drop_table("dispatch_batch_orders")

    op.drop_index("ix_dispatch_batches_rider_status", table_name="dispatch_batches")
    op.drop_index("ix_dispatch_batches_batch_status", table_name="dispatch_batches")
    op.drop_index("ix_dispatch_batches_rider_id", table_name="dispatch_batches")
    op.drop_table("dispatch_batches")
    sa.Enum(*BATCH_STATUS_VALUES, name="batch_status_enum").drop(op.get_bind(), checkfirst=True)
