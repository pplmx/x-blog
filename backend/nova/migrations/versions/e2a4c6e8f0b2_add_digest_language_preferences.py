"""add digest language preferences to reader prefs and newsletter subscribers.

Revision ID: e2a4c6e8f0b2
Revises: d0b2f4a6c8e1
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e2a4c6e8f0b2"
down_revision: str | Sequence[str] | None = "d0b2f4a6c8e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in ("reader_notification_prefs", "newsletter_subscribers"):
        if inspector.has_table(table):
            columns = {c["name"] for c in inspector.get_columns(table)}
            if "digest_language" not in columns:
                op.add_column(
                    table,
                    sa.Column("digest_language", sa.String(length=2), nullable=True),
                )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in ("reader_notification_prefs", "newsletter_subscribers"):
        if inspector.has_table(table):
            columns = {c["name"] for c in inspector.get_columns(table)}
            if "digest_language" in columns:
                op.drop_column(table, "digest_language")
