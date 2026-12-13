"""urgent calls: a confirmed phone number, call settings, and "urgent" on watchers and
follow-ups

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None

FALSE = sa.false()


def upgrade() -> None:
    # Plain ADD COLUMNs: no table is rebuilt.
    add = op.add_column
    add("notify_settings", sa.Column("phone", sa.String(16), nullable=True))
    add("notify_settings", sa.Column("phone_verified", sa.Boolean(), nullable=False,
                                     server_default=FALSE))  # fmt: skip
    add("notify_settings", sa.Column("phone_code_hash", sa.String(64), nullable=True))
    add("notify_settings", sa.Column("phone_code_expires_at", sa.DateTime(timezone=True),
                                     nullable=True))  # fmt: skip
    add("notify_settings", sa.Column("phone_code_attempts", sa.Integer(), nullable=False,
                                     server_default="0"))  # fmt: skip
    add("notify_settings", sa.Column("calls_enabled", sa.Boolean(), nullable=False,
                                     server_default=FALSE))  # fmt: skip
    add("notify_settings", sa.Column("call_at_night", sa.Boolean(), nullable=False,
                                     server_default=FALSE))  # fmt: skip
    add("notify_settings", sa.Column("call_name", sa.String(40), nullable=False,
                                     server_default=""))  # fmt: skip
    add("watchers", sa.Column("urgent", sa.Boolean(), nullable=False, server_default=FALSE))
    add("follow_ups", sa.Column("urgent", sa.Boolean(), nullable=False, server_default=FALSE))


def downgrade() -> None:
    with op.batch_alter_table("follow_ups") as batch:
        batch.drop_column("urgent")
    with op.batch_alter_table("watchers") as batch:
        batch.drop_column("urgent")
    with op.batch_alter_table("notify_settings") as batch:
        for col in (
            "call_name",
            "call_at_night",
            "calls_enabled",
            "phone_code_attempts",
            "phone_code_expires_at",
            "phone_code_hash",
            "phone_verified",
            "phone",
        ):
            batch.drop_column(col)
