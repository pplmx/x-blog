"""add reader_saved_searches table.

Revision ID: b4d6f8a0c2e4
Revises: a3f5c7e9b1d4
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4d6f8a0c2e4"
down_revision: str | Sequence[str] | None = "a3f5c7e9b1d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("reader_saved_searches"):
        op.create_table(
            "reader_saved_searches",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("reader_id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=60), nullable=False),
            sa.Column("q", sa.String(length=200), nullable=False),
            sa.Column("category", sa.String(length=50), nullable=True),
            sa.Column("tag", sa.String(length=50), nullable=True),
            sa.Column("series", sa.String(length=200), nullable=True),
            sa.Column("author_id", sa.Integer(), nullable=True),
            sa.Column("language", sa.String(length=2), nullable=True),
            sa.Column("sort", sa.String(length=16), nullable=False, server_default="relevance"),
            sa.Column("date_from", sa.String(length=40), nullable=True),
            sa.Column("date_to", sa.String(length=40), nullable=True),
            sa.Column("notify", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("reader_id", "name", name="uq_reader_saved_searches_reader_name"),
        )
        op.create_index("ix_reader_saved_searches_reader_id", "reader_saved_searches", ["reader_id"])
        op.create_index("ix_reader_saved_searches_id", "reader_saved_searches", ["id"])


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("reader_saved_searches"):
        op.drop_table("reader_saved_searches")
