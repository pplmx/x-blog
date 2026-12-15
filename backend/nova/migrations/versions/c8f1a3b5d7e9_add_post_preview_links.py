"""add post_preview_links table

Brand-new additive table holding issued preview links: the JWT carries a
unique jti, while this row is the revocation/lifecycle authority (revoke one,
revoke all, expiry, creator token_version and admin role). No existing table
is touched, so the SQLite-can't-add-FK constraint does not apply; post and user
deletion purge rows explicitly at the API layer like other additive tables.

Revision ID: c8f1a3b5d7e9
Revises: b2c3d4e5f6a8
Create Date: 2026-12-15 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8f1a3b5d7e9"
down_revision: str | Sequence[str] | None = "b2c3d4e5f6a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("post_preview_links"):
        op.create_table(
            "post_preview_links",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("post_id", sa.Integer(), nullable=False),
            sa.Column("jti", sa.String(length=64), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False),
            sa.Column("created_by_id", sa.Integer(), nullable=False),
            sa.Column("creator_token_version", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            sa.Column("revoked_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_post_preview_links_id", "post_preview_links", ["id"])
        op.create_index("ix_post_preview_links_post_id", "post_preview_links", ["post_id"])
        op.create_index("ix_post_preview_links_jti", "post_preview_links", ["jti"], unique=True)
        op.create_index("ix_post_preview_links_created_by_id", "post_preview_links", ["created_by_id"])
        op.create_index("ix_post_preview_links_expires_at", "post_preview_links", ["expires_at"])


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if sa.inspect(bind).has_table("post_preview_links"):
        op.drop_table("post_preview_links")
