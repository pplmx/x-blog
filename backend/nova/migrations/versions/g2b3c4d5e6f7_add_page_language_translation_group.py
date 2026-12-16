"""add content language and translation group to pages

Adds a non-null ``language`` column to ``pages`` plus a nullable
``translation_group_key`` and a unique index on
``(translation_group_key, language)``: linked page translations share the key
and at most one page per language can belong to a group (NULL keys repeat
freely under SQLite and PostgreSQL unique semantics). Existing rows are
backfilled to DEFAULT_POST_LANGUAGE (validated against the supported zh/en set;
defaults to zh) and the column keeps a zh server default for raw inserts.
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "g2b3c4d5e6f7"
down_revision: str | Sequence[str] | None = "c4e6a8b0d2f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SUPPORTED_LANGUAGES = ("zh", "en")


def _configured_language() -> str:
    value = os.getenv("DEFAULT_POST_LANGUAGE", "zh").strip().lower()
    if value not in _SUPPORTED_LANGUAGES:
        raise ValueError("DEFAULT_POST_LANGUAGE must be one of: zh, en")
    return value


def _columns(table: str) -> set[str]:
    bind = op.get_bind()
    return {column["name"] for column in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("pages"):
        return
    configured = _configured_language()
    if "language" not in _columns("pages"):
        op.add_column(
            "pages",
            sa.Column("language", sa.String(length=8), nullable=False, server_default="zh"),
        )
        bind.execute(sa.text("UPDATE pages SET language = :language"), {"language": configured})
    index_names = {idx["name"] for idx in sa.inspect(bind).get_indexes("pages")}
    if "ix_pages_language" not in index_names:
        op.create_index("ix_pages_language", "pages", ["language"])
    if "translation_group_key" not in _columns("pages"):
        op.add_column(
            "pages",
            sa.Column("translation_group_key", sa.String(length=36), nullable=True),
        )
    if "uq_pages_translation_group_language" not in index_names:
        op.create_index(
            "uq_pages_translation_group_language",
            "pages",
            ["translation_group_key", "language"],
            unique=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("pages"):
        return
    index_names = {idx["name"] for idx in sa.inspect(bind).get_indexes("pages")}
    if "uq_pages_translation_group_language" in index_names:
        op.drop_index("uq_pages_translation_group_language", table_name="pages")
    if "translation_group_key" in _columns("pages"):
        op.drop_column("pages", "translation_group_key")
    if "ix_pages_language" in index_names:
        op.drop_index("ix_pages_language", table_name="pages")
    if "language" in _columns("pages"):
        op.drop_column("pages", "language")
