"""add post_manifests for signed publication version manifests

Brand-new additive table; no existing table is touched, so no SQLite FK-alter
constraint applies. The post_id column is a plain integer with explicit
cleanup on post deletion, matching the other additive post child tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b9e4f6a8c0d2"
down_revision: str | Sequence[str] | None = "g4e6b8d0f2c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("post_manifests"):
        op.create_table(
            "post_manifests",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("post_id", sa.Integer(), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("publication_sha256", sa.String(length=64), nullable=False),
            sa.Column("manifest_sha256", sa.String(length=64), nullable=False),
            sa.Column("canonical_json", sa.Text(), nullable=False),
            sa.Column("signature", sa.String(length=128), nullable=False),
            sa.Column("key_id", sa.String(length=80), nullable=False),
            sa.Column("public_key", sa.String(length=64), nullable=False),
            sa.Column("signed_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("post_id", "version", name="uq_post_manifests_post_version"),
        )
        op.create_index("ix_post_manifests_id", "post_manifests", ["id"])
        op.create_index("ix_post_manifests_post_id", "post_manifests", ["post_id"])
        op.create_index("ix_post_manifests_post_version", "post_manifests", ["post_id", "version"])


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if sa.inspect(bind).has_table("post_manifests"):
        op.drop_table("post_manifests")
