"""add hashed recovery-code storage for admin and reader 2FA

Recovery codes are generated at enrollment and stored only as SHA-256 hashes;
the plaintext list is shown once. A nullable text column keeps the migration
portable across SQLite and PostgreSQL.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b2c3d4e5f6a8"
down_revision: str | Sequence[str] | None = "a1b2c3d4e5f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _cols(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Upgrade schema."""
    for table in ("users", "reader_accounts"):
        if sa.inspect(op.get_bind()).has_table(table) and "two_factor_recovery_hashes" not in _cols(table):
            op.add_column(table, sa.Column("two_factor_recovery_hashes", sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    for table in ("users", "reader_accounts"):
        if sa.inspect(op.get_bind()).has_table(table) and "two_factor_recovery_hashes" in _cols(table):
            op.drop_column(table, "two_factor_recovery_hashes")
