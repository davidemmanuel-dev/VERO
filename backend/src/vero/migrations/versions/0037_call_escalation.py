"""call escalation: notification levels, acknowledgement, call outcome; voice words

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None

WHEN = sa.DateTime(timezone=True)


def upgrade() -> None:
    add = op.add_column
    add("notifications", sa.Column("level", sa.String(10), nullable=False,
                                   server_default="normal"))  # fmt: skip
    for col in ("acked_at", "escalate_at", "recall_at", "call_at"):
        add("notifications", sa.Column(col, WHEN, nullable=True))
    add("notifications", sa.Column("call_sid", sa.String(64), nullable=True))
    add("notifications", sa.Column("call_status", sa.String(20), nullable=True))
    add("notify_settings", sa.Column("call_details", sa.Boolean(), nullable=False,
                                     server_default=sa.true()))  # fmt: skip
    add("notify_settings", sa.Column("last_call_at", WHEN, nullable=True))
    op.create_table(
        "voice_words",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column(
            "user_id", sa.String(32), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("heard", sa.String(60), nullable=False),
        sa.Column("meant", sa.String(60), nullable=False),
        sa.Column("created_at", WHEN, nullable=False),
    )
    op.create_index("ix_voice_words_user_id", "voice_words", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_voice_words_user_id", "voice_words")
    op.drop_table("voice_words")
    with op.batch_alter_table("notify_settings") as batch:
        batch.drop_column("last_call_at")
        batch.drop_column("call_details")
    with op.batch_alter_table("notifications") as batch:
        for col in ("call_status", "call_sid", "call_at", "recall_at", "escalate_at",
                    "acked_at", "level"):  # fmt: skip
            batch.drop_column(col)
