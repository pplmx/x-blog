"""add partial due scheduled fanout index

The due-fanout gauge and the periodic worker both select published posts whose
``publish_at`` has passed and whose ``new_post_notified_at`` stamp is still
NULL. That predicate is selective only while there is a backlog, but a scrape
or worker tick otherwise scans the whole posts table. A partial index keeps the
claim query ordered by ``publish_at`` and avoids indexing already-announced or
unscheduled posts. PostgreSQL-only, like the other concurrent performance
indexes; SQLite tests stay on the small-table plan.

Revision ID: 2065ae69c25e
Revises: 7057607172d5
Create Date: 2026-12-09 17:44:46.341389

"""

from collections.abc import Sequence

from alembic import op

revision: str = "2065ae69c25e"
down_revision: str | Sequence[str] | None = "7057607172d5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "ix_posts_due_scheduled_fanout"


def upgrade() -> None:
    """Add the partial due-fanout index on PostgreSQL."""
    if op.get_bind().dialect.name != "postgresql":
        return
    with op.get_context().autocommit_block():
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
            "ON posts (publish_at, id) "
            "WHERE published IS TRUE AND publish_at IS NOT NULL AND new_post_notified_at IS NULL"
        )


def downgrade() -> None:
    """Drop the partial due-fanout index on PostgreSQL."""
    if op.get_bind().dialect.name != "postgresql":
        return
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
