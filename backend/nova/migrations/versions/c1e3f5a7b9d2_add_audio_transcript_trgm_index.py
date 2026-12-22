"""add pg_trgm GIN index on post audio transcripts

CJK/mixed substring search now includes posts.audio_transcript just like
title/excerpt/content. The existing pg_trgm indexes cover only the original
three columns, so long or mixed-term transcript searches would fall back to a
sequential scan. Add the matching GIN trigram index on audio_transcript.

PostgreSQL-only and migration-only, following the existing trigram migration:
SQLite has no pg_trgm, and a model-level index would make create_all fail.

Revision ID: c1e3f5a7b9d2
Revises: b9d1e3f5a7c9
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c1e3f5a7b9d2"
down_revision: str | Sequence[str] | None = "b9d1e3f5a7c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "ix_posts_trgm_audio_transcript"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    """Install the transcript trigram index on PostgreSQL only."""
    if not _is_postgres():
        return
    with op.get_context().autocommit_block():
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} ON posts USING gin (audio_transcript gin_trgm_ops)"
        )


def downgrade() -> None:
    """Drop the transcript trigram index; leave the shared extension installed."""
    if not _is_postgres():
        return
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
