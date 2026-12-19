"""add page_preview_links table

Brand-new additive table holding issued static-page preview links: the JWT
carries a unique jti, while this row is the revocation and lifecycle authority
(revoke one/all, expiry, creator token_version and admin role). No existing
table is touched; page and user deletion purge rows explicitly at the API
layer like other additive tables.

Revision ID: b9d2e3f4a5b6
Revises: a8c1d2e3f4a5
Create Date: 2026-12-20 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b9d2e3f4a5b6"
down_revision: str | Sequence[str] | None = "a8c1d2e3f4a5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("page_preview_links"):
        op.create_table(
            "page_preview_links",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("page_id", sa.Integer(), nullable=False),
            sa.Column("jti", sa.String(length=64), nullable=False),
            sa.Column("language", sa.String(length=8), nullable=False),
            sa.Column("slug", sa.String(length=200), nullable=False),
            sa.Column("created_by_id", sa.Integer(), nullable=False),
            sa.Column(
                "creator_token_version",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("0"),
            ),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            sa.Column("revoked_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_page_preview_links_id", "page_preview_links", ["id"])
        op.create_index("ix_page_preview_links_page_id", "page_preview_links", ["page_id"])
        op.create_index(
            "ix_page_preview_links_jti",
            "page_preview_links",
            ["jti"],
            unique=True,
        )
        op.create_index(
            "ix_page_preview_links_created_by_id",
            "page_preview_links",
            ["created_by_id"],
        )
        op.create_index(
            "ix_page_preview_links_expires_at",
            "page_preview_links",
            ["expires_at"],
        )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if sa.inspect(bind).has_table("page_preview_links"):
        op.drop_table("page_preview_links")
