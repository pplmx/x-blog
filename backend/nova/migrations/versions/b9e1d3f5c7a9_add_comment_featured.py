"""add moderator featured flag to comments.

Revision ID: b9e1d3f5c7a9
Revises: a7c9e1f3b5d7
Create Date: 2026-12-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b9e1d3f5c7a9"
down_revision: str | Sequence[str] | None = "a7c9e1f3b5d7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("comments"):
        columns = {c["name"] for c in inspector.get_columns("comments")}
        if "is_featured" not in columns:
            op.add_column(
                "comments",
                sa.Column("is_featured", sa.Boolean(), nullable=False, server_default=sa.false()),
            )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("comments"):
        columns = {c["name"] for c in inspector.get_columns("comments")}
        if "is_featured" in columns:
            op.drop_column("comments", "is_featured")
