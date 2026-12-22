"""add is_public to reader_highlights.

Explicit per-highlight sharing switch, default false for every existing row.
The private note is never exposed by the public share endpoint.

Revision ID: d9b1c3e5f7a9
Revises: c1d3e5f7a9b1
Create Date: 2026-12-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d9b1c3e5f7a9"
down_revision: str | Sequence[str] | None = "c1d3e5f7a9b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("reader_highlights"):
        return
    columns = {c["name"] for c in sa.inspect(bind).get_columns("reader_highlights")}
    if "is_public" not in columns:
        op.add_column(
            "reader_highlights",
            sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.false()),
        )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("reader_highlights"):
        return
    columns = {c["name"] for c in sa.inspect(bind).get_columns("reader_highlights")}
    if "is_public" in columns:
        op.drop_column("reader_highlights", "is_public")
