"""task triggers: a task that runs when something happens (a reply, a watched page)

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A plain ADD COLUMN: the table isn't rebuilt.
    op.add_column("scheduled_tasks", sa.Column("trigger", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("scheduled_tasks") as batch:
        batch.drop_column("trigger")
