"""mark whether the post bigram sidecar is fully backfilled

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-12-08 00:00:00.000000

The state row starts false. scripts/backfill_search_bigrams.py flips it after
a successful full refresh; the search router keeps the unindexed-post
candidate union until then.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3d4e5f6a7b8"
down_revision: str | Sequence[str] | None = "b2c3d4e5f6a7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "search_index_state",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("ready", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    state = sa.table("search_index_state", sa.column("id", sa.Integer()), sa.column("ready", sa.Boolean()))
    op.bulk_insert(state, [{"id": 1, "ready": False}])


def downgrade() -> None:
    op.drop_table("search_index_state")
