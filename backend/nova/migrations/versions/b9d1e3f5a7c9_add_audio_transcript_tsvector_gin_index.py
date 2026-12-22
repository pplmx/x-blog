"""add GIN index on the audio-transcript tsvector expression

Audio articles keep their spoken-word transcript in posts.audio_transcript.
Searching that column with PostgreSQL's ASCII tsvector path needs its own
functional GIN index because the existing post-search GIN index covers the
title/excerpt/content expression only. Keeping the two indexes separate means
the existing index expression (and its query planner path) stays untouched; a
transcript match is OR-ed with the existing content match and can use a
BitmapOr across both indexes.

Like the existing post-search tsvector migration this is PostgreSQL-only and
migration-only: SQLite uses the dialect-agnostic ILIKE branch and has no
to_tsvector/GIN, and declaring expression indexes on the model would make
Base.metadata.create_all fail on SQLite.

Revision ID: b9d1e3f5a7c9
Revises: f3a5c7e9b1d4
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b9d1e3f5a7c9"
down_revision: str | Sequence[str] | None = "f3a5c7e9b1d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "ix_posts_tsvector_audio_transcript"

# Must match repositories/search.py's transcript_vector expression EXACTLY
# (modulo type casts PostgreSQL folds) or the planner will not use the index.
INDEX_DDL = (
    "CREATE INDEX CONCURRENTLY "
    f"{INDEX_NAME} ON posts USING gin "
    "(to_tsvector('english', COALESCE(audio_transcript, '')))"
)


def upgrade() -> None:
    """Add the audio-transcript tsvector GIN index on PostgreSQL only."""
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    exists = bind.execute(
        sa.text(
            "SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relname = :name AND n.nspname = current_schema()"
        ),
        {"name": INDEX_NAME},
    ).scalar()
    if exists:
        return
    with op.get_context().autocommit_block():
        op.execute(sa.text(INDEX_DDL))


def downgrade() -> None:
    """Remove the audio-transcript tsvector GIN index (PostgreSQL only)."""
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    exists = bind.execute(
        sa.text(
            "SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relname = :name AND n.nspname = current_schema()"
        ),
        {"name": INDEX_NAME},
    ).scalar()
    if not exists:
        return
    with op.get_context().autocommit_block():
        op.execute(sa.text(f"DROP INDEX CONCURRENTLY {INDEX_NAME}"))
