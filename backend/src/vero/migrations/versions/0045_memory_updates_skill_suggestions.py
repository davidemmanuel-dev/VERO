"""Memory suggestions that update an older memory, and skills Vero suggests

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("memories") as batch:
        batch.add_column(sa.Column("replaces_id", sa.String(32), nullable=True))
    with op.batch_alter_table("skills") as batch:
        batch.add_column(
            sa.Column("suggested", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(sa.Column("conversation_id", sa.String(32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("skills") as batch:
        batch.drop_column("conversation_id")
        batch.drop_column("suggested")
    with op.batch_alter_table("memories") as batch:
        batch.drop_column("replaces_id")
