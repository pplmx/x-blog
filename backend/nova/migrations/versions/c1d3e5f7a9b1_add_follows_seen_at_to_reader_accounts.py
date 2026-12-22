"""add follows_seen_at to reader_accounts.

Stores the reader's last follows-feed visit cursor (naive UTC) so the feed can
mark posts and followed-reader comments as new since the previous visit. One
additive nullable column; existing readers start with NULL (no new markers on
their first visit).

Revision ID: c1d3e5f7a9b1
Revises: b9d2e3f4a5b6
Create Date: 2026-12-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c1d3e5f7a9b1"
down_revision: str | Sequence[str] | None = "b9d2e3f4a5b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("reader_accounts"):
        return
    columns = {c["name"] for c in sa.inspect(bind).get_columns("reader_accounts")}
    if "follows_seen_at" not in columns:
        op.add_column(
            "reader_accounts",
            sa.Column("follows_seen_at", sa.DateTime(), nullable=True),
        )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("reader_accounts"):
        return
    columns = {c["name"] for c in sa.inspect(bind).get_columns("reader_accounts")}
    if "follows_seen_at" in columns:
        op.drop_column("reader_accounts", "follows_seen_at")
