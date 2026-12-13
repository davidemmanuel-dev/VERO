"""notification previews: check-in and review notifications start with their first words

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notify_settings",
        sa.Column("previews", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    with op.batch_alter_table("notify_settings") as batch:
        batch.drop_column("previews")
