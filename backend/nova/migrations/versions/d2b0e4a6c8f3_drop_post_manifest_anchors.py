"""drop post_manifest_anchors after removing external OpenTimestamps sidecar

The anchor sidecar relied on public calendars and is replaced by self-managed
local manifest proofing; drop the additive table while keeping the prior
migration in history so databases that already applied it upgrade cleanly.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d2b0e4a6c8f3"
down_revision: str | Sequence[str] | None = "c1a9d3f5b7e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop the external anchor proof table if present."""
    bind = op.get_bind()
    if sa.inspect(bind).has_table("post_manifest_anchors"):
        op.drop_table("post_manifest_anchors")


def downgrade() -> None:
    """Recreate the historical external anchor table for downgrade parity."""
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
