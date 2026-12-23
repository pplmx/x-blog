"""add missing runtime indexes for additive reader/content tables

Several additive migrations declared ``index=True`` on table columns but used
``op.create_table`` without matching ``op.create_index`` calls, so migrated
databases never got the ORM-declared indexes (SQLite tests using
``create_all`` masked the drift). Add those indexes plus composite indexes for
the hot list/follow/comment queries. PostgreSQL builds concurrently.

Revision ID: q8m1n3p5r7t9
Revises: d4f6a8c0e2b4
Create Date: 2026-12-20 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "q8m1n3p5r7t9"
down_revision: str | Sequence[str] | None = "d4f6a8c0e2b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    # Declared index=True in models but absent from the original create_table
    # migrations.
    ("reader_bookmarks", "ix_reader_bookmarks_reader_id", ("reader_id",)),
    ("reader_bookmarks", "ix_reader_bookmarks_post_id", ("post_id",)),
    ("reader_bookmarks", "ix_reader_bookmarks_folder_id", ("folder_id",)),
    ("reader_post_likes", "ix_reader_post_likes_reader_id", ("reader_id",)),
    ("reader_post_likes", "ix_reader_post_likes_post_id", ("post_id",)),
    ("reading_history", "ix_reading_history_reader_id", ("reader_id",)),
    ("reading_history", "ix_reading_history_post_id", ("post_id",)),
    ("reader_notifications", "ix_reader_notifications_reader_id", ("reader_id",)),
    ("reader_notifications", "ix_reader_notifications_read_at", ("read_at",)),
    ("tag_follows", "ix_tag_follows_reader_id", ("reader_id",)),
    ("tag_follows", "ix_tag_follows_tag_id", ("tag_id",)),
    ("category_follows", "ix_category_follows_reader_id", ("reader_id",)),
    ("category_follows", "ix_category_follows_category_id", ("category_id",)),
    ("series_follows", "ix_series_follows_reader_id", ("reader_id",)),
    ("series_follows", "ix_series_follows_series_id", ("series_id",)),
    ("post_views_daily", "ix_post_views_daily_post_id", ("post_id",)),
    # Composite indexes for hot WHERE/ORDER paths.
    (
        "reader_bookmarks",
        "ix_reader_bookmarks_reader_created_post",
        ("reader_id", "created_at", "post_id"),
    ),
    (
        "reader_bookmarks",
        "ix_reader_bookmarks_reader_folder_done_created",
        ("reader_id", "folder_id", "done", "created_at"),
    ),
    (
        "reader_post_likes",
        "ix_reader_post_likes_reader_created_post",
        ("reader_id", "created_at", "post_id"),
    ),
    ("reader_notifications", "ix_reader_notifications_reader_id_id", ("reader_id", "id")),
    ("post_views_daily", "ix_post_views_daily_day_post_views", ("day", "post_id", "views")),
    (
        "comments",
        "ix_comments_post_approved_featured_created",
        ("post_id", "is_approved", "is_featured", "created_at"),
    ),
    ("comments", "ix_comments_approved_created", ("is_approved", "created_at")),
    ("posts", "ix_posts_published_created_at", ("published", "created_at")),
    ("posts", "ix_posts_series_order", ("series_id", "series_order")),
)


def _existing_indexes(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return set()
    return {index["name"] for index in inspector.get_indexes(table) if index.get("name")}


def upgrade() -> None:
    """Create indexes that are missing on migrated databases."""
    dialect = op.get_bind().dialect.name
    for table, name, columns in INDEXES:
        if name in _existing_indexes(table):
            continue
        column_sql = ", ".join(columns)
        if dialect == "postgresql":
            with op.get_context().autocommit_block():
                op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {table} ({column_sql})")
        else:
            op.create_index(name, table, list(columns))


def downgrade() -> None:
    """Drop the indexes added by this revision."""
    dialect = op.get_bind().dialect.name
    for table, name, _columns in reversed(INDEXES):
        if name not in _existing_indexes(table):
            continue
        if dialect == "postgresql":
            with op.get_context().autocommit_block():
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
        else:
            op.drop_index(name, table_name=table)
