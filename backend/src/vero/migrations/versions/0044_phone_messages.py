"""Vero Phone: paired phones, and the message notifications they pass on

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("devices", sa.Column("kind", sa.String(8), nullable=False, server_default="pc"))
    op.add_column(
        "devices", sa.Column("alerts", sa.Boolean(), nullable=False, server_default=sa.true())
    )
    op.add_column(
        "devices", sa.Column("previews", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.add_column(
        "device_pairings", sa.Column("kind", sa.String(8), nullable=False, server_default="pc")
    )
    op.create_table(
        "phone_messages",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column(
            "user_id", sa.String(32), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "device_id",
            sa.String(32),
            sa.ForeignKey("devices.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("app", sa.String(24), nullable=False),
        sa.Column("sender", sa.String(80), nullable=False),
        sa.Column("text", sa.String(300), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("device_id", "key", name="uq_phone_messages_device_key"),
    )
    op.create_index("ix_phone_messages_user_id", "phone_messages", ["user_id"])
    op.create_index("ix_phone_messages_device_id", "phone_messages", ["device_id"])
    op.create_index("ix_phone_messages_received_at", "phone_messages", ["received_at"])


def downgrade() -> None:
    op.drop_table("phone_messages")
    op.drop_column("device_pairings", "kind")
    op.drop_column("devices", "previews")
    op.drop_column("devices", "alerts")
    op.drop_column("devices", "kind")
