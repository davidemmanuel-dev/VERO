"""remote approval sessions bound to pending actions

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-19
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "remote_approval_sessions",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.String(length=32), nullable=False),
        sa.Column("conversation_id", sa.String(length=32), nullable=False),
        sa.Column("approval_id", sa.String(length=32), nullable=False),
        sa.Column("action_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["conversations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_index(
        "ix_remote_approval_sessions_user_id",
        "remote_approval_sessions",
        ["user_id"],
    )
    op.create_index(
        "ix_remote_approval_sessions_conversation_id",
        "remote_approval_sessions",
        ["conversation_id"],
    )
    op.create_index(
        "ix_remote_approval_sessions_approval_id",
        "remote_approval_sessions",
        ["approval_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_remote_approval_sessions_approval_id",
        table_name="remote_approval_sessions",
    )
    op.drop_index(
        "ix_remote_approval_sessions_conversation_id",
        table_name="remote_approval_sessions",
    )
    op.drop_index(
        "ix_remote_approval_sessions_user_id",
        table_name="remote_approval_sessions",
    )
    op.drop_table("remote_approval_sessions")
