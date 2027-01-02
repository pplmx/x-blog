"""add remaining model-declared indexes

Revision ID: u9c1d3e5f7a9
Revises: s2b3c4d5e6f7
Create Date: 2027-01-03 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "u9c1d3e5f7a9"
down_revision: str | Sequence[str] | None = "s2b3c4d5e6f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("post_revisions", "ix_post_revisions_post_id", ("post_id",)),
    ("post_revisions", "ix_post_revisions_created_at", ("created_at",)),
    ("page_revisions", "ix_page_revisions_page_id", ("page_id",)),
    ("page_revisions", "ix_page_revisions_created_at", ("created_at",)),
    ("bookmark_folders", "ix_bookmark_folders_reader_id", ("reader_id",)),
    ("reader_notifications", "ix_reader_notifications_created_at", ("created_at",)),
)


def _existing_indexes(table: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return set()
    return {index["name"] for index in inspector.get_indexes(table) if index.get("name")}


def upgrade() -> None:
    """Upgrade schema."""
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
    """Downgrade schema."""
    dialect = op.get_bind().dialect.name
    for table, name, _columns in reversed(INDEXES):
        if name not in _existing_indexes(table):
            continue
        if dialect == "postgresql":
            with op.get_context().autocommit_block():
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
        else:
            op.drop_index(name, table_name=table)
