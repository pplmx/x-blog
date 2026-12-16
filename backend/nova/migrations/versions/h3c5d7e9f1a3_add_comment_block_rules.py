"""add comment_block_rules table.

Brand-new additive table only — no existing table is touched. Stores normalized
keyword/domain rules with a unique (kind, value) pair so case-insensitive
duplicates are rejected at the database boundary as well.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "h3c5d7e9f1a3"
down_revision: str | Sequence[str] | None = "g2b3c4d5e6f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("comment_block_rules"):
        op.create_table(
            "comment_block_rules",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("kind", sa.String(length=16), nullable=False),
            sa.Column("value", sa.String(length=253), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("kind", "value", name="uq_comment_block_rules_kind_value"),
        )
        op.create_index("ix_comment_block_rules_id", "comment_block_rules", ["id"])


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if sa.inspect(bind).has_table("comment_block_rules"):
        op.drop_table("comment_block_rules")
