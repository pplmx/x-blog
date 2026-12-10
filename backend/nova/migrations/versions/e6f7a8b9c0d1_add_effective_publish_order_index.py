"""add the effective-publish ordering index for feeds and exact CJK search

Post list/feed/search pages order by ``COALESCE(publish_at, created_at) DESC,
id DESC``. Without a matching btree index the planner sorts every public post;
on the 50k benchmark the broad ``评论`` page took ~1.9 s even after the exact
two-character sidecar route. The partial expression index lets that page stop
after the requested rows while preserving the same ordering expression.

PostgreSQL-only and concurrent: SQLite tests keep their existing plans, and
the index is not declared on the ORM model (same convention as the tsvector
and trigram indexes).

Revision ID: e6f7a8b9c0d1
Revises: f1c59affd4eb
Create Date: 2026-12-10 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e6f7a8b9c0d1"
down_revision: str | Sequence[str] | None = "f1c59affd4eb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "ix_posts_effective_publish"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    """Add the partial effective-publish ordering index on PostgreSQL."""
    if not _is_postgres():
        return
    bind = op.get_bind()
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
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
            "ON posts USING btree ((COALESCE(publish_at, created_at)) DESC, id DESC) "
            "WHERE published IS TRUE"
        )


def downgrade() -> None:
    """Drop the effective-publish ordering index on PostgreSQL."""
    if not _is_postgres():
        return
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
