"""add last_totp_step to users and reader_accounts

Tracks the highest accepted TOTP time-step so a captured login challenge and
code cannot be replayed to mint another session.

Revision ID: s2b3c4d5e6f7
Revises: r1a2b3c4d5e6
Create Date: 2026-12-31 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "s2b3c4d5e6f7"
down_revision: str | Sequence[str] | None = "r1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in ("users", "reader_accounts"):
        if not inspector.has_table(table):
            continue
        columns = {c["name"] for c in inspector.get_columns(table)}
        if "last_totp_step" not in columns:
            op.add_column(table, sa.Column("last_totp_step", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in ("users", "reader_accounts"):
        if not inspector.has_table(table):
            continue
        columns = {c["name"] for c in inspector.get_columns(table)}
        if "last_totp_step" in columns:
            op.drop_column(table, "last_totp_step")
