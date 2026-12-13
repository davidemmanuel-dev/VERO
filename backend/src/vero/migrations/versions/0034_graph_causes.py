"""graph causes: why a fact happened (a reason, and the earlier fact that led to it)

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("graph_relations") as batch:
        batch.add_column(sa.Column("reason", sa.String(300), nullable=False, server_default=""))
        batch.add_column(sa.Column("because_id", sa.String(32), nullable=True))
        batch.create_foreign_key(
            "fk_graph_relations_because",
            "graph_relations",
            ["because_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_graph_relations_because_id", ["because_id"])


def downgrade() -> None:
    with op.batch_alter_table("graph_relations") as batch:
        batch.drop_index("ix_graph_relations_because_id")
        batch.drop_constraint("fk_graph_relations_because", type_="foreignkey")
        batch.drop_column("because_id")
        batch.drop_column("reason")
