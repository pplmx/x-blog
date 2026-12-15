"""add post translation group key

Adds a nullable ``translation_group_key`` to ``posts`` with a unique index on
``(translation_group_key, language)``: linked translations share the key and
at most one post per language can belong to a group. Existing ungrouped rows
keep NULL (SQLite and PostgreSQL allow repeated NULLs in a unique index).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f1a2b3c4d5e6"
down_revision: str | Sequence[str] | None = "e1a2b3c4d5f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    bind = op.get_bind()
    return {column["name"] for column in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("posts"):
        return
    if "translation_group_key" not in _columns("posts"):
        op.add_column(
            "posts",
            sa.Column("translation_group_key", sa.String(length=36), nullable=True),
        )
    index_names = {idx["name"] for idx in sa.inspect(bind).get_indexes("posts")}
    if "uq_posts_translation_group_language" not in index_names:
        op.create_index(
            "uq_posts_translation_group_language",
            "posts",
            ["translation_group_key", "language"],
            unique=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("posts"):
        return
    index_names = {idx["name"] for idx in sa.inspect(bind).get_indexes("posts")}
    if "uq_posts_translation_group_language" in index_names:
        op.drop_index("uq_posts_translation_group_language", table_name="posts")
    if "translation_group_key" in _columns("posts"):
        op.drop_column("posts", "translation_group_key")
