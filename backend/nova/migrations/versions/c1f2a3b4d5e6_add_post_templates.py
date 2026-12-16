"""add post_templates table

Brand-new additive table for reusable admin post templates. No existing table
is touched; template names are unique and taxonomy defaults are stored as
natural keys so SQLite and PostgreSQL share the same schema.

Revision ID: c1f2a3b4d5e6
Revises: d2e3f4a5b6c7
Create Date: 2026-12-16 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c1f2a3b4d5e6"
down_revision: str | Sequence[str] | None = "d2e3f4a5b6c7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEXES = (
    ("ix_post_templates_id", ["id"], False),
    ("ix_post_templates_name", ["name"], True),
)


def upgrade() -> None:
    """Upgrade schema (idempotent)."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("post_templates"):
        op.create_table(
            "post_templates",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("description", sa.String(length=500), nullable=True),
            sa.Column("title", sa.String(length=200), nullable=True),
            sa.Column("slug", sa.String(length=200), nullable=True),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("category_name", sa.String(length=50), nullable=True),
            sa.Column("tags_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("series_slug", sa.String(length=200), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )
        existing_indexes: set[str] = set()
    else:
        existing_indexes = {index["name"] for index in inspector.get_indexes("post_templates")}
    for name, columns, unique in _INDEXES:
        if name not in existing_indexes:
            op.create_index(name, "post_templates", columns, unique=unique)


def downgrade() -> None:
    """Downgrade schema (idempotent)."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("post_templates"):
        existing_indexes = {index["name"] for index in inspector.get_indexes("post_templates")}
        for name, _columns, _unique in _INDEXES:
            if name in existing_indexes:
                op.drop_index(name, table_name="post_templates")
        op.drop_table("post_templates")
