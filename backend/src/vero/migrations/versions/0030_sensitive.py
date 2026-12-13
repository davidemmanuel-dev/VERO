"""sensitive: memories and knowledge bases that only a local model may read

Revision ID: 0030
Revises: 0028
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("memories", "knowledge_bases"):
        op.add_column(
            table,
            sa.Column("sensitive", sa.Boolean(), nullable=False, server_default=sa.false()),
        )


def downgrade() -> None:
    for table in ("memories", "knowledge_bases"):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("sensitive")
