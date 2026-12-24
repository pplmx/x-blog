"""add posts.reading_minutes (denormalized reading-time estimate)

Public list/feed/sitemap queries used to materialize ``posts.content`` just to
compute ``reading_time`` in Python. This additive nullable INTEGER column caches
``reading_minutes(content)``; the ORM write listener maintains it on every
insert/update, and this migration backfills existing rows from their current
content so displayed reading times do not change on deploy.

Revision ID: r1a2b3c4d5e6
Revises: q8m1n3p5r7t9
Create Date: 2026-12-24 00:00:00.000000

"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "r1a2b3c4d5e6"
down_revision: str | Sequence[str] | None = "q8m1n3p5r7t9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Frozen copy of app.schemas.reading_minutes — migrations must not import app
# code (a migration is a snapshot; a later edit to the helper must not rewrite
# history). Keep in sync with schemas.py when the estimate formula changes.
_CJK_RE = re.compile(r"[⺀-⻿㐀-䶿一-鿿豈-﫿]")
_MD_STRIP_RE = re.compile(r"[#*`\n]")


def _reading_minutes(content: str | None) -> int:
    if not content:
        return 1
    text = _MD_STRIP_RE.sub(" ", content)
    tokens = text.split()
    cjk_chars = sum(len(_CJK_RE.findall(t)) for t in tokens)
    non_cjk_words = sum(1 for t in tokens if not _CJK_RE.search(t))
    words = non_cjk_words + cjk_chars
    return max(1, round(words / 200))


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("posts"):
        return
    columns = {c["name"] for c in sa.inspect(bind).get_columns("posts")}
    if "reading_minutes" not in columns:
        op.add_column("posts", sa.Column("reading_minutes", sa.Integer(), nullable=True))

    # Backfill existing rows row-by-row from their current content (dialect
    # portable: SQLite + PostgreSQL).
    rows = bind.execute(sa.text("SELECT id, content FROM posts")).fetchall()
    for post_id, content in rows:
        bind.execute(
            sa.text("UPDATE posts SET reading_minutes = :m WHERE id = :pid"),
            {"m": _reading_minutes(content), "pid": post_id},
        )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if sa.inspect(bind).has_table("posts"):
        columns = {c["name"] for c in sa.inspect(bind).get_columns("posts")}
        if "reading_minutes" in columns:
            op.drop_column("posts", "reading_minutes")
