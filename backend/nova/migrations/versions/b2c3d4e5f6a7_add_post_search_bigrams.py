"""add the CJK bigram search sidecar

Revision ID: b2c3d4e5f6a7
Revises: 9b8c7d6e5f4a
Create Date: 2026-12-07 00:00:00.000000

The table is additive and optional: the search router treats posts without
rows as unindexed candidates, so an empty table preserves the existing
ILIKE behavior. A post write replaces its rows transactionally; existing
posts are populated by scripts/backfill_search_bigrams.py.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b2c3d4e5f6a7"
down_revision: str | Sequence[str] | None = "9b8c7d6e5f4a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "post_search_bigrams",
        sa.Column("post_id", sa.Integer(), nullable=False),
        sa.Column("bigram", sa.String(length=8), nullable=False),
        sa.PrimaryKeyConstraint("post_id", "bigram"),
    )
    op.create_index(
        "ix_post_search_bigrams_bigram_post",
        "post_search_bigrams",
        ["bigram", "post_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_post_search_bigrams_bigram_post", table_name="post_search_bigrams")
    op.drop_table("post_search_bigrams")
