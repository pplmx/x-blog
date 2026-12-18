"""add webmentions table for the default-off receiver

Additive moderation queue for verified external Webmentions. Rows carry a
plain-integer post_id (no DB-level FK, matching other post-child tables) and a
unique (post_id, source_url) pair so repeated submissions are idempotent.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f3d5a7c9e1b2"
down_revision: str | Sequence[str] | None = "d5e7f9a1b3c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("webmentions"):
        op.create_table(
            "webmentions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("post_id", sa.Integer(), nullable=False),
            sa.Column("source_url", sa.String(length=2048), nullable=False),
            sa.Column("target_url", sa.String(length=2048), nullable=False),
            sa.Column("source_title", sa.String(length=300), nullable=True),
            sa.Column("source_ip", sa.String(length=50), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
            sa.Column("reject_reason", sa.String(length=200), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("reviewed_at", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("post_id", "source_url", name="uq_webmentions_post_source"),
        )
        op.create_index("ix_webmentions_id", "webmentions", ["id"])
        op.create_index("ix_webmentions_post_id", "webmentions", ["post_id"])
        op.create_index("ix_webmentions_status", "webmentions", ["status"])


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("webmentions"):
        op.drop_table("webmentions")
