"""add bookmark folder public visibility flag.

Revision ID: a3f5c7e9b1d4
Revises: e2a4c6e8f0b2
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3f5c7e9b1d4"
down_revision: str | Sequence[str] | None = "e2a4c6e8f0b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("bookmark_folders"):
        columns = {c["name"] for c in inspector.get_columns("bookmark_folders")}
        if "is_public" not in columns:
            op.add_column(
                "bookmark_folders",
                sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.false()),
            )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("bookmark_folders"):
        columns = {c["name"] for c in inspector.get_columns("bookmark_folders")}
        if "is_public" in columns:
            op.drop_column("bookmark_folders", "is_public")
