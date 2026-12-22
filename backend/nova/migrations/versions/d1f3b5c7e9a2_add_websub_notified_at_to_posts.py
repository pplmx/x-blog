"""add websub_notified_at to posts.

Adds the durable WebSub publish marker used by the default-off periodic
publisher. Additive column only, defensively skipped if already present.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d1f3b5c7e9a2"
down_revision: str | Sequence[str] | None = "c9e1f3a5b7d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("posts"):
        return
    cols = {c["name"] for c in sa.inspect(bind).get_columns("posts")}
    if "websub_notified_at" not in cols:
        op.add_column("posts", sa.Column("websub_notified_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("posts"):
        return
    cols = {c["name"] for c in sa.inspect(bind).get_columns("posts")}
    if "websub_notified_at" in cols:
        op.drop_column("posts", "websub_notified_at")
