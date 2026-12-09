"""add tag feed lookup index

The tag feed filters ``post_tags.tag_id`` and then joins back to posts. The
existing primary key is ``(post_id, tag_id)``, so a tag-first lookup still
scans post_tags rows by tag. On the 50k benchmark corpus the tag feed took
~157 ms versus ~75 ms for the unfiltered home feed; this composite index gives
the tag-first path its own ordered lookup. PostgreSQL-only concurrent index;
SQLite tests keep the existing primary-key plan.

Revision ID: 7057607172d5
Revises: 793cadba80c9
Create Date: 2026-12-09 16:28:36.740841

"""

from collections.abc import Sequence

from alembic import op

revision: str = "7057607172d5"
down_revision: str | Sequence[str] | None = "793cadba80c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "ix_post_tags_tag_id_post_id"


def upgrade() -> None:
    """Add the tag-first lookup index on PostgreSQL."""
    if op.get_bind().dialect.name != "postgresql":
        return
    with op.get_context().autocommit_block():
        op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} ON post_tags (tag_id, post_id)")


def downgrade() -> None:
    """Drop the tag-first lookup index on PostgreSQL."""
    if op.get_bind().dialect.name != "postgresql":
        return
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
