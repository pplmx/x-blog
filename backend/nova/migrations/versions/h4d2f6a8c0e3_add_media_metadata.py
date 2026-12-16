"""add media_metadata table for media-library alt text and caption.

Uploaded images are filesystem-backed, so this additive table stores optional
alt text and caption keyed by the canonical original upload URL. No existing
table is touched; deleting an original removes its row. Rows round-trip in the
v2 JSON backup snapshot as an additive natural-keyed collection.

Revision ID: h4d2f6a8c0e3
Revises: g2b3c4d5e6f7
Create Date: 2026-12-16 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "h4d2f6a8c0e3"
down_revision: str | Sequence[str] | None = "g2b3c4d5e6f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("media_metadata"):
        op.create_table(
            "media_metadata",
            sa.Column("url", sa.String(length=255), primary_key=True),
            sa.Column("alt_text", sa.String(length=500), nullable=False, server_default=""),
            sa.Column("caption", sa.String(length=2000), nullable=False, server_default=""),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if sa.inspect(bind).has_table("media_metadata"):
        op.drop_table("media_metadata")
