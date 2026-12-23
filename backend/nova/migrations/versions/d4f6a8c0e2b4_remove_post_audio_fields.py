"""remove post audio fields and transcript indexes.

Audio/podcast/read-aloud support was removed from the product. The historical
migrations that introduced ``audio_*`` columns and two PostgreSQL transcript
indexes remain in the chain so existing databases upgrade in place; this
revision drops those indexes and columns.

Revision ID: d4f6a8c0e2b4
Revises: c1e3f5a7b9d2
Create Date: 2026-12-23 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4f6a8c0e2b4"
down_revision: str | Sequence[str] | None = "c1e3f5a7b9d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_AUDIO_COLUMNS = (
    "audio_url",
    "audio_transcript",
    "audio_duration_seconds",
)
_TRANSCRIPT_INDEXES = (
    "ix_posts_tsvector_audio_transcript",
    "ix_posts_trgm_audio_transcript",
)


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Drop transcript indexes and the audio columns from posts/revisions."""
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            for index in _TRANSCRIPT_INDEXES:
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {index}")

    for table in ("posts", "post_revisions"):
        if not sa.inspect(bind).has_table(table):
            continue
        existing = _columns(table)
        for name in _AUDIO_COLUMNS:
            if name in existing:
                op.drop_column(table, name)


def downgrade() -> None:
    """Restore nullable audio columns and the PostgreSQL transcript indexes."""
    bind = op.get_bind()
    columns = {
        "audio_url": sa.Column("audio_url", sa.String(500), nullable=True),
        "audio_transcript": sa.Column("audio_transcript", sa.Text(), nullable=True),
        "audio_duration_seconds": sa.Column("audio_duration_seconds", sa.Integer(), nullable=True),
    }
    for table in ("posts", "post_revisions"):
        if not sa.inspect(bind).has_table(table):
            continue
        existing = _columns(table)
        for name, column in columns.items():
            if name not in existing:
                op.add_column(table, column)

    if bind.dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
            op.execute(
                "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
                "ix_posts_trgm_audio_transcript ON posts USING gin (audio_transcript gin_trgm_ops)"
            )
            op.execute(
                "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
                "ix_posts_tsvector_audio_transcript ON posts USING gin "
                "(to_tsvector('english', COALESCE(audio_transcript, '')))"
            )
