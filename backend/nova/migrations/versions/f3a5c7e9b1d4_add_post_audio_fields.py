"""add optional audio fields to posts and post_revisions.

Additive nullable columns: audio_url, audio_transcript and
audio_duration_seconds. Existing rows remain ordinary text posts and podcast
feeds skip them until audio is attached.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f3a5c7e9b1d4"
down_revision: str | Sequence[str] | None = "d1f3b5c7e9a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _cols(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _add_columns(table: str) -> None:
    columns = {
        "audio_url": sa.Column("audio_url", sa.String(500), nullable=True),
        "audio_transcript": sa.Column("audio_transcript", sa.Text(), nullable=True),
        "audio_duration_seconds": sa.Column("audio_duration_seconds", sa.Integer(), nullable=True),
    }
    existing = _cols(table)
    for name, column in columns.items():
        if name not in existing:
            op.add_column(table, column)


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    for table in ("posts", "post_revisions"):
        if sa.inspect(bind).has_table(table):
            _add_columns(table)


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    for table in ("posts", "post_revisions"):
        if not sa.inspect(bind).has_table(table):
            continue
        existing = _cols(table)
        for name in ("audio_duration_seconds", "audio_transcript", "audio_url"):
            if name in existing:
                op.drop_column(table, name)
