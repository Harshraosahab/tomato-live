"""Add support_messages table for Part 10 AI support conversation history persistence.

Existing `support_conversations` only stores conversation metadata (`customer_user_id`,
`order_id`, `conversation_status`, timestamps) and cannot persist multi-turn message
history or tool-grounding audit fields across restarts.

Revision ID: 0004_support_messages
Revises: 0003_part8_concurrency_indexes
Create Date: 2026-12-26 00:50:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004_support_messages"
down_revision: str | None = "0003_part8_concurrency_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "support_messages",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "conversation_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("support_conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sender_role", sa.String(length=20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "order_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("orders.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("delay_category", sa.String(length=64), nullable=True),
        sa.Column("tools_used", sa.JSON(), nullable=False),
        sa.Column(
            "grounded_in_order_data",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "provider",
            sa.String(length=40),
            nullable=False,
            server_default="deterministic_fallback",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_support_messages_conversation_id",
        "support_messages",
        ["conversation_id"],
    )
    op.create_index(
        "ix_support_messages_conv_created",
        "support_messages",
        ["conversation_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_support_messages_conv_created", table_name="support_messages")
    op.drop_index("ix_support_messages_conversation_id", table_name="support_messages")
    op.drop_table("support_messages")
