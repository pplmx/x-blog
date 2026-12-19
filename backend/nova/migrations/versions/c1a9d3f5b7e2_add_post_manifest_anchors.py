"""add post_manifest_anchors for OpenTimestamps manifest anchors

Brand-new additive table nested under post_manifests; manifest_id and post_id
are plain integers with explicit cleanup on post deletion, matching the other
additive post child tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c1a9d3f5b7e2"
down_revision: str | Sequence[str] | None = "b9e4f6a8c0d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("post_manifest_anchors"):
        op.create_table(
            "post_manifest_anchors",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("post_id", sa.Integer(), nullable=False),
            sa.Column("manifest_id", sa.Integer(), nullable=False),
            sa.Column("manifest_sha256", sa.String(length=64), nullable=False),
            sa.Column("provider", sa.String(length=32), nullable=False),
            sa.Column("proof", sa.Text(), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("block_heights_json", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Column("confirmed_at", sa.DateTime(), nullable=True),
            sa.UniqueConstraint(
                "manifest_id",
                "provider",
                name="uq_post_manifest_anchors_manifest_provider",
            ),
        )
        op.create_index("ix_post_manifest_anchors_id", "post_manifest_anchors", ["id"])
        op.create_index("ix_post_manifest_anchors_post_id", "post_manifest_anchors", ["post_id"])


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if sa.inspect(bind).has_table("post_manifest_anchors"):
        op.drop_table("post_manifest_anchors")
