"""add Twilio Call SID to remote approval sessions

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-19
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "remote_approval_sessions",
        sa.Column("call_sid", sa.String(length=34), nullable=True),
    )
    op.create_index(
        "ix_remote_approval_sessions_call_sid",
        "remote_approval_sessions",
        ["call_sid"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_remote_approval_sessions_call_sid",
        table_name="remote_approval_sessions",
    )
    op.drop_column("remote_approval_sessions", "call_sid")
