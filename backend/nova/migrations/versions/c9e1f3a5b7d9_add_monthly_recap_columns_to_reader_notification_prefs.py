"""add monthly recap columns to reader_notification_prefs.

Adds the opt-in monthly reading recap toggle and its idempotency timestamp.
Both columns are additive and defensively skipped when already present.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c9e1f3a5b7d9"
down_revision: str | Sequence[str] | None = "b4d6f8a0c2e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("reader_notification_prefs"):
        return
    cols = {c["name"] for c in sa.inspect(bind).get_columns("reader_notification_prefs")}
    if "email_monthly_recap" not in cols:
        op.add_column(
            "reader_notification_prefs",
            sa.Column("email_monthly_recap", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        )
    if "monthly_recap_sent_at" not in cols:
        op.add_column("reader_notification_prefs", sa.Column("monthly_recap_sent_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("reader_notification_prefs"):
        return
    cols = {c["name"] for c in sa.inspect(bind).get_columns("reader_notification_prefs")}
    for name in ("email_monthly_recap", "monthly_recap_sent_at"):
        if name in cols:
            op.drop_column("reader_notification_prefs", name)
