"""make reading_history.viewed_at non-null

Every history write path already sets viewed_at; drop the legacy nullability.

Revision ID: b7e8f9a0c1d2
Revises: c1f2a3b4d5e6
Create Date: 2026-12-17 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e8f9a0c1d2"
down_revision: str | Sequence[str] | None = "c1f2a3b4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DELETE FROM reading_history WHERE viewed_at IS NULL")
    with op.batch_alter_table("reading_history") as batch_op:
        batch_op.alter_column("viewed_at", existing_type=sa.DateTime(), nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("reading_history") as batch_op:
        batch_op.alter_column("viewed_at", existing_type=sa.DateTime(), nullable=True)
