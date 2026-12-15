"""add content language to posts and post revisions

Adds a non-null ``language`` column to ``posts`` and ``post_revisions``.
Existing rows are backfilled to DEFAULT_POST_LANGUAGE (validated against the
supported zh/en set; defaults to zh) and the schema default stays zh for raw
inserts. An index on posts.language supports the upcoming language filters.
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e1a2b3c4d5f6"
down_revision: str | Sequence[str] | None = "c8f1a3b5d7e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SUPPORTED_LANGUAGES = ("zh", "en")


def _configured_language() -> str:
    value = os.getenv("DEFAULT_POST_LANGUAGE", "zh").strip().lower()
    if value not in _SUPPORTED_LANGUAGES:
        raise ValueError("DEFAULT_POST_LANGUAGE must be one of: zh, en")
    return value


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    configured = _configured_language()

    if sa.inspect(bind).has_table("posts") and "language" not in _columns("posts"):
        op.add_column(
            "posts",
            sa.Column("language", sa.String(length=8), nullable=False, server_default="zh"),
        )
        bind.execute(sa.text("UPDATE posts SET language = :language"), {"language": configured})
    if sa.inspect(bind).has_table("posts"):
        index_names = {idx["name"] for idx in sa.inspect(bind).get_indexes("posts")}
        if "ix_posts_language" not in index_names:
            op.create_index("ix_posts_language", "posts", ["language"])

    if sa.inspect(bind).has_table("post_revisions") and "language" not in _columns("post_revisions"):
        op.add_column(
            "post_revisions",
            sa.Column("language", sa.String(length=8), nullable=False, server_default="zh"),
        )
        bind.execute(
            sa.text("UPDATE post_revisions SET language = :language"),
            {"language": configured},
        )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if sa.inspect(bind).has_table("posts"):
        index_names = {idx["name"] for idx in sa.inspect(bind).get_indexes("posts")}
        if "ix_posts_language" in index_names:
            op.drop_index("ix_posts_language", table_name="posts")
        if "language" in _columns("posts"):
            op.drop_column("posts", "language")
    if sa.inspect(bind).has_table("post_revisions") and "language" in _columns("post_revisions"):
        op.drop_column("post_revisions", "language")
