"""Index chat_messages by (channel_id, id) for fast random quotes.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-13
"""

from __future__ import annotations

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ``!rq`` seeks a random id within one channel and reads the next row in
    # id order. This index makes that an index range scan instead of a full
    # sequential scan of every message in the channel.
    op.create_index(
        op.f("ix_chat_messages_channel_id"),
        "chat_messages",
        ["channel_id", "id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_chat_messages_channel_id"), table_name="chat_messages")
