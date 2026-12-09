"""add pg_trgm indexes for mixed/long post search

The CJK bigram router only handles a single, pure-CJK term. Mixed terms such
as ``索引-2714`` still use the exact ILIKE fallback, which scans all posts.
The 50k prototype (scripts/prototype_cjk_search.py, 2026-12-09) showed
pg_trgm GIN indexes on title/excerpt/content taking that no-match query from
~5.9 s to a few milliseconds. The exact ILIKE predicates and result semantics
are unchanged; PostgreSQL can use the indexes for 3+ character patterns, while
the bigram sidecar remains the selective path for two-character CJK terms.

PostgreSQL-only and migration-only:

- pg_trgm/GIN are not available on SQLite. The default test backend returns
  early, keeping ``alembic upgrade head`` on the SQLite drift gate green.
- The indexes are not declared on the model: a GIN index using gin_trgm_ops
  would make Base.metadata.create_all on SQLite fail. Autogenerate ignores
  index differences by default, so ``alembic check`` stays clean.
- Index creation is concurrent and idempotent; a partially applied migration
  or a database where an operator already created the index is left alone.
- Creating the extension requires a role allowed to install trusted
  extensions. The deployment documentation notes this prerequisite.

Revision ID: 793cadba80c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-09 14:11:54.260744

"""

from collections.abc import Sequence

from alembic import op

revision: str = "793cadba80c9"
down_revision: str | Sequence[str] | None = "c3d4e5f6a7b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEXES = (
    ("ix_posts_trgm_title", "title"),
    ("ix_posts_trgm_excerpt", "excerpt"),
    ("ix_posts_trgm_content", "content"),
)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    """Install pg_trgm and add concurrent GIN indexes on PostgreSQL only."""
    if not _is_postgres():
        return
    with op.get_context().autocommit_block():
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        for index_name, column in INDEXES:
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {index_name} ON posts USING gin ({column} gin_trgm_ops)"
            )


def downgrade() -> None:
    """Drop the trigram indexes; leave the shared extension installed."""
    if not _is_postgres():
        return
    with op.get_context().autocommit_block():
        for index_name, _column in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {index_name}")
