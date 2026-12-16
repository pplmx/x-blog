"""add slug_redirects manual and enabled flags

Adds ``is_manual`` (default false) and ``enabled`` (default true) to
``slug_redirects`` so admins can manage manual redirects separately from
automatic re-slug rows and can disable a redirect without deleting it.
Existing rows adopt the defaults, preserving automatic resolution behavior.
Idempotent for create_all-era databases.

Revision ID: d2e3f4a5b6c7
Revises: a9d1e3f5b7c9
Create Date: 2026-12-16 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d2e3f4a5b6c7"
down_revision: str | Sequence[str] | None = "a9d1e3f5b7c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Upgrade schema (idempotent)."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("slug_redirects"):
        return
    existing = _columns("slug_redirects")
    if "is_manual" not in existing:
        op.add_column(
            "slug_redirects",
            sa.Column("is_manual", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    if "enabled" not in existing:
        op.add_column(
            "slug_redirects",
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        )


def downgrade() -> None:
    """Downgrade schema (idempotent)."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("slug_redirects"):
        return
    existing = _columns("slug_redirects")
    if "enabled" in existing:
        op.drop_column("slug_redirects", "enabled")
    if "is_manual" in existing:
        op.drop_column("slug_redirects", "is_manual")
