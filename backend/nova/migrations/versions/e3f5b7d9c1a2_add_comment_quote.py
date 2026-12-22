"""add quote to comments.

Bounded plain-text excerpt quoted from the post body or parent comment;
nullable so existing comments are unchanged and rendered escaped by the UI.

Revision ID: e3f5b7d9c1a2
Revises: d9b1c3e5f7a9
Create Date: 2026-12-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e3f5b7d9c1a2"
down_revision: str | Sequence[str] | None = "d9b1c3e5f7a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("comments"):
        return
    columns = {c["name"] for c in sa.inspect(bind).get_columns("comments")}
    if "quote" not in columns:
        op.add_column("comments", sa.Column("quote", sa.String(length=300), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("comments"):
        return
    columns = {c["name"] for c in sa.inspect(bind).get_columns("comments")}
    if "quote" in columns:
        op.drop_column("comments", "quote")
