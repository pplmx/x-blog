"""add publication_ledger_entries for the local signed manifest ledger

Brand-new additive table; entries deliberately have no post_id FK or cleanup
so the local append-only publication history survives post deletion.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e3c5a7b9d1f4"
down_revision: str | Sequence[str] | None = "d2b0e4a6c8f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the local publication ledger table."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("publication_ledger_entries"):
        op.create_table(
            "publication_ledger_entries",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("sequence", sa.Integer(), nullable=False),
            sa.Column("entry_hash", sa.String(length=64), nullable=False),
            sa.Column("canonical_json", sa.Text(), nullable=False),
            sa.Column("signature", sa.String(length=128), nullable=False),
            sa.Column("key_id", sa.String(length=80), nullable=False),
            sa.Column("public_key", sa.String(length=64), nullable=False),
            sa.Column("recorded_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("sequence", name="uq_publication_ledger_entries_sequence"),
        )
        op.create_index(
            "ix_publication_ledger_entries_id",
            "publication_ledger_entries",
            ["id"],
        )
        op.create_index(
            "ix_publication_ledger_entries_entry_hash",
            "publication_ledger_entries",
            ["entry_hash"],
        )


def downgrade() -> None:
    """Drop the local publication ledger table."""
    bind = op.get_bind()
    if sa.inspect(bind).has_table("publication_ledger_entries"):
        op.drop_table("publication_ledger_entries")
