"""add webmention_outbox table for explicit admin-triggered sends

Records one row per (post, target) pair with attempt count, discovered
endpoint, response status, and last error; delete_post purges rows with the
other post-child tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "g4e6b8d0f2c3"
down_revision: str | Sequence[str] | None = "f3d5a7c9e1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("webmention_outbox"):
        op.create_table(
            "webmention_outbox",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("post_id", sa.Integer(), nullable=False),
            sa.Column("source_url", sa.String(length=2048), nullable=False),
            sa.Column("target_url", sa.String(length=2048), nullable=False),
            sa.Column("endpoint_url", sa.String(length=2048), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("response_status", sa.Integer(), nullable=True),
            sa.Column("last_error", sa.String(length=300), nullable=True),
            sa.Column("last_attempt_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint(
                "post_id",
                "target_url",
                name="uq_webmention_outbox_post_target",
            ),
        )
        op.create_index("ix_webmention_outbox_id", "webmention_outbox", ["id"])
        op.create_index("ix_webmention_outbox_post_id", "webmention_outbox", ["post_id"])
        op.create_index("ix_webmention_outbox_status", "webmention_outbox", ["status"])


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("webmention_outbox"):
        op.drop_table("webmention_outbox")
