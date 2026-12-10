"""stamp existing due scheduled posts

One-time backfill for databases that predate the scheduled-post fan-out stamp.
Without it, the first worker start after an upgrade would treat every historical
scheduled post whose ``publish_at`` has passed as unannounced and fan it out to
followers. The cutoff is the migration time: posts that crossed before this
deploy stay quiet; later crossings use the normal worker/read-sweep path.

The explicit CLI (``scripts/stamp_scheduled_notifications.py``) remains for
operators who need a different cutoff.

Revision ID: f1c59affd4eb
Revises: 2065ae69c25e
Create Date: 2026-12-09 18:30:00.000000

"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "f1c59affd4eb"
down_revision: str | Sequence[str] | None = "2065ae69c25e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Stamp only posts that were already due when this migration ran."""
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("posts"):
        return
    posts = sa.table(
        "posts",
        sa.column("published", sa.Boolean),
        sa.column("publish_at", sa.DateTime),
        sa.column("new_post_notified_at", sa.DateTime),
    )
    cutoff = datetime.now(UTC).replace(tzinfo=None)
    op.execute(
        posts.update()
        .where(
            posts.c.published.is_(True),
            posts.c.publish_at.is_not(None),
            posts.c.publish_at <= cutoff,
            posts.c.new_post_notified_at.is_(None),
        )
        .values(new_post_notified_at=cutoff)
    )


def downgrade() -> None:
    """The one-time notification backfill is not reversible."""
