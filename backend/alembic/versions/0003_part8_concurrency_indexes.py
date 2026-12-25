"""Add partial unique indexes on dispatch_offers to enforce one pending and one accepted offer per order.

Revision ID: 0003_part8_concurrency_indexes
Revises: 0002_dispatch_outbox_events
Create Date: 2026-12-25 23:45:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003_part8_concurrency_indexes"
down_revision: str | None = "0002_dispatch_outbox_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "uq_dispatch_offers_one_pending_per_order",
        "dispatch_offers",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("offer_status = 'pending'"),
        sqlite_where=sa.text("offer_status = 'pending'"),
    )
    op.create_index(
        "uq_dispatch_offers_one_accepted_per_order",
        "dispatch_offers",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("offer_status = 'accepted'"),
        sqlite_where=sa.text("offer_status = 'accepted'"),
    )


def downgrade() -> None:
    op.drop_index("uq_dispatch_offers_one_accepted_per_order", table_name="dispatch_offers")
    op.drop_index("uq_dispatch_offers_one_pending_per_order", table_name="dispatch_offers")
