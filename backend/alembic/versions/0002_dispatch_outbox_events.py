"""Add transactional dispatch_outbox_events table and outbox_event_status_enum.

Revision ID: 0002_dispatch_outbox_events
Revises: 0001_initial_schema
Create Date: 2026-12-25 22:45:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0002_dispatch_outbox_events"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _enum_type(name: str, *values: str) -> postgresql.ENUM:
    return postgresql.ENUM(*values, name=name, create_type=False)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        postgresql.ENUM(
            "pending",
            "published",
            "failed",
            name="outbox_event_status_enum",
        ).create(bind, checkfirst=True)

    json_type = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

    op.create_table(
        "dispatch_outbox_events",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column(
            "aggregate_type",
            sa.String(length=64),
            nullable=False,
            server_default="order",
        ),
        sa.Column("aggregate_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("payload", json_type, nullable=False),
        sa.Column(
            "status",
            _enum_type("outbox_event_status_enum", "pending", "published", "failed"),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            "attempts >= 0",
            name=op.f("ck_dispatch_outbox_events_attempts_non_negative"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dispatch_outbox_events")),
    )
    op.create_index(
        op.f("ix_dispatch_outbox_events_event_id"),
        "dispatch_outbox_events",
        ["event_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_dispatch_outbox_events_event_type"),
        "dispatch_outbox_events",
        ["event_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dispatch_outbox_events_aggregate_id"),
        "dispatch_outbox_events",
        ["aggregate_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dispatch_outbox_events_status"),
        "dispatch_outbox_events",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dispatch_outbox_events_next_retry_at"),
        "dispatch_outbox_events",
        ["next_retry_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dispatch_outbox_events_created_at"),
        "dispatch_outbox_events",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_dispatch_outbox_status_next_retry",
        "dispatch_outbox_events",
        ["status", "next_retry_at", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_dispatch_outbox_aggregate",
        "dispatch_outbox_events",
        ["aggregate_type", "aggregate_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_dispatch_outbox_aggregate", table_name="dispatch_outbox_events")
    op.drop_index("ix_dispatch_outbox_status_next_retry", table_name="dispatch_outbox_events")
    op.drop_index(op.f("ix_dispatch_outbox_events_created_at"), table_name="dispatch_outbox_events")
    op.drop_index(op.f("ix_dispatch_outbox_events_next_retry_at"), table_name="dispatch_outbox_events")
    op.drop_index(op.f("ix_dispatch_outbox_events_status"), table_name="dispatch_outbox_events")
    op.drop_index(op.f("ix_dispatch_outbox_events_aggregate_id"), table_name="dispatch_outbox_events")
    op.drop_index(op.f("ix_dispatch_outbox_events_event_type"), table_name="dispatch_outbox_events")
    op.drop_index(op.f("ix_dispatch_outbox_events_event_id"), table_name="dispatch_outbox_events")
    op.drop_table("dispatch_outbox_events")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        postgresql.ENUM(name="outbox_event_status_enum").drop(bind, checkfirst=True)
