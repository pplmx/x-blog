"""bind post_preview_links to the post's language and slug

Adds nullable ``language`` and ``slug`` columns to ``post_preview_links`` so a
preview token only resolves while the post still matches the language and slug
it was minted for. Existing rows keep NULL (the mutation paths revoke them on
any status/language/slug change and the resolver treats NULL as unbound).

Revision ID: c4e6a8b0d2f4
Revises: f1a2b3c4d5e6
Create Date: 2026-12-16 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4e6a8b0d2f4"
down_revision: str | Sequence[str] | None = "f1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("post_preview_links"):
        return
    existing = _columns("post_preview_links")
    if "language" not in existing:
        op.add_column("post_preview_links", sa.Column("language", sa.String(length=8), nullable=True))
    if "slug" not in existing:
        op.add_column("post_preview_links", sa.Column("slug", sa.String(length=200), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("post_preview_links"):
        return
    existing = _columns("post_preview_links")
    if "slug" in existing:
        op.drop_column("post_preview_links", "slug")
    if "language" in existing:
        op.drop_column("post_preview_links", "language")
