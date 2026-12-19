"""add page_revisions table for per-page version history

Immutable snapshots of a static page's editable fields, captured on every
admin create/import/update and before a restore. Additive table; no existing
DDL is touched. The page_id column is a plain integer (indexed), matching the
project's SQLite-safe additive-table convention.

Revision ID: a8c1d2e3f4a5
Revises: e3c5a7b9d1f4
Create Date: 2026-12-20 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a8c1d2e3f4a5"
down_revision: str | Sequence[str] | None = "e3c5a7b9d1f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("page_revisions"):
        op.create_table(
            "page_revisions",
            sa.Column("id", sa.Integer(), primary_key=True, index=True),
            sa.Column("page_id", sa.Integer(), nullable=False, index=True),
            sa.Column("title", sa.String(length=200), nullable=False),
            sa.Column("slug", sa.String(length=200), nullable=False),
            sa.Column(
                "language",
                sa.String(length=8),
                nullable=False,
                server_default="zh",
            ),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column(
                "published",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column("created_at", sa.DateTime(), nullable=True, index=True),
        )


def downgrade() -> None:
    """Downgrade schema."""
    if sa.inspect(op.get_bind()).has_table("page_revisions"):
        op.drop_table("page_revisions")
