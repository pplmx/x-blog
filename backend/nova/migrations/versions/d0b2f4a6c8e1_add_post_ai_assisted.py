"""add ai_assisted transparency flag to posts.

Revision ID: d0b2f4a6c8e1
Revises: b9e1d3f5c7a9
Create Date: 2026-12-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d0b2f4a6c8e1"
down_revision: str | Sequence[str] | None = "b9e1d3f5c7a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("posts"):
        columns = {c["name"] for c in inspector.get_columns("posts")}
        if "ai_assisted" not in columns:
            op.add_column(
                "posts",
                sa.Column("ai_assisted", sa.Boolean(), nullable=False, server_default=sa.false()),
            )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("posts"):
        columns = {c["name"] for c in inspector.get_columns("posts")}
        if "ai_assisted" in columns:
            op.drop_column("posts", "ai_assisted")
