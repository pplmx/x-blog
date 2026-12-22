"""add post helpfulness feedback and zero-result search counts.

Revision ID: a7c9e1f3b5d7
Revises: e3f5b7d9c1a2
Create Date: 2026-12-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7c9e1f3b5d7"
down_revision: str | Sequence[str] | None = "e3f5b7d9c1a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("search_logs"):
        columns = {c["name"] for c in inspector.get_columns("search_logs")}
        if "zero_count" not in columns:
            op.add_column(
                "search_logs",
                sa.Column("zero_count", sa.Integer(), nullable=False, server_default="0"),
            )
    if not inspector.has_table("post_feedback"):
        op.create_table(
            "post_feedback",
            sa.Column("post_id", sa.Integer(), nullable=False),
            sa.Column("helpful_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("unhelpful_count", sa.Integer(), nullable=False, server_default="0"),
            sa.PrimaryKeyConstraint("post_id"),
        )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("post_feedback"):
        op.drop_table("post_feedback")
    if inspector.has_table("search_logs"):
        columns = {c["name"] for c in inspector.get_columns("search_logs")}
        if "zero_count" in columns:
            op.drop_column("search_logs", "zero_count")
