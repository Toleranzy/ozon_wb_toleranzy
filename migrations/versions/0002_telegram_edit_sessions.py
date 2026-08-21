"""Persist Telegram draft editing sessions.

Revision ID: 0002
Revises: 0001
Create Date: 2026-08-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "telegram_edit_sessions",
        sa.Column("chat_id", sa.String(length=100), nullable=False),
        sa.Column("message_id", sa.String(length=36), nullable=False),
        sa.Column("expires_at_epoch", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("chat_id"),
    )
    op.create_index(
        "ix_telegram_edit_sessions_message_id",
        "telegram_edit_sessions",
        ["message_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_telegram_edit_sessions_message_id",
        table_name="telegram_edit_sessions",
    )
    op.drop_table("telegram_edit_sessions")
