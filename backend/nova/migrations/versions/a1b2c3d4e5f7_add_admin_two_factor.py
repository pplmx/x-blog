"""add admin TOTP two-factor columns

Admins get the same second-factor shape as readers: a seed plus an enabled
flag. Existing accounts start with 2FA off; the seed is never exposed by the
API and is cleared when 2FA is disabled.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e5f7"
down_revision: str | Sequence[str] | None = "e6f7a8b9c0d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _cols(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    """Upgrade schema."""
    if not sa.inspect(op.get_bind()).has_table("users"):
        return
    cols = _cols("users")
    if "two_factor_secret" not in cols:
        op.add_column("users", sa.Column("two_factor_secret", sa.String(length=64), nullable=True))
    if "two_factor_enabled" not in cols:
        # server_default backfills existing admins as 2FA-off.
        op.add_column(
            "users",
            sa.Column("two_factor_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        )


def downgrade() -> None:
    """Downgrade schema."""
    if not sa.inspect(op.get_bind()).has_table("users"):
        return
    cols = _cols("users")
    if "two_factor_enabled" in cols:
        op.drop_column("users", "two_factor_enabled")
    if "two_factor_secret" in cols:
        op.drop_column("users", "two_factor_secret")
