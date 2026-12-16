"""add audit_logs table

Persistent admin audit trail for security-sensitive mutations. A brand-new
additive table only — no existing table is touched, and the migration is
idempotent (table/index creation checks) so create_all-era DBs adopt cleanly.
Audit rows are independent of content/auth tables and excluded from content
backup snapshots.

Revision ID: a9d1e3f5b7c9
Revises: z7d2c4e6f8a0, g2b3c4d5e6f7
Create Date: 2026-12-16 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a9d1e3f5b7c9"
down_revision: str | Sequence[str] | None = ("z7d2c4e6f8a0", "g2b3c4d5e6f7")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEXES = (
    ("ix_audit_logs_id", ["id"], False),
    ("ix_audit_logs_created_at", ["created_at"], False),
    ("ix_audit_logs_actor_id", ["actor_id"], False),
    ("ix_audit_logs_action", ["action"], False),
)


def upgrade() -> None:
    """Upgrade schema (idempotent)."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("audit_logs"):
        op.create_table(
            "audit_logs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("actor_id", sa.Integer(), nullable=True),
            sa.Column("actor_role", sa.String(length=20), nullable=False),
            sa.Column("action", sa.String(length=80), nullable=False),
            sa.Column("target_summary", sa.String(length=1000), nullable=False),
            sa.Column("metadata_json", sa.Text(), nullable=False, server_default="{}"),
        )
        existing_indexes: set[str] = set()
    else:
        existing_indexes = {index["name"] for index in inspector.get_indexes("audit_logs")}
    for name, columns, unique in _INDEXES:
        if name not in existing_indexes:
            op.create_index(name, "audit_logs", columns, unique=unique)


def downgrade() -> None:
    """Downgrade schema (idempotent)."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("audit_logs"):
        existing_indexes = {index["name"] for index in inspector.get_indexes("audit_logs")}
        for name, _columns, _unique in _INDEXES:
            if name in existing_indexes:
                op.drop_index(name, table_name="audit_logs")
        op.drop_table("audit_logs")
