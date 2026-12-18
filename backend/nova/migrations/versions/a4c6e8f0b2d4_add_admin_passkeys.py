"""add admin passkey credentials and challenges

Brand-new additive tables for WebAuthn admin passkeys: one registered
credential per authenticator and short-lived single-use ceremony challenges.
No existing table is touched, so no SQLite FK-alter constraint applies.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a4c6e8f0b2d4"
down_revision: str | Sequence[str] | None = "b7e8f9a0c1d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("admin_passkey_credentials"):
        op.create_table(
            "admin_passkey_credentials",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("credential_id", sa.String(length=1024), nullable=False),
            sa.Column("public_key", sa.Text(), nullable=False),
            sa.Column("sign_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("transports", sa.String(length=255), nullable=True),
            sa.Column("device_type", sa.String(length=32), nullable=True),
            sa.Column("backed_up", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("last_used_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_admin_passkey_credentials_id", "admin_passkey_credentials", ["id"])
        op.create_index("ix_admin_passkey_credentials_user_id", "admin_passkey_credentials", ["user_id"])
        op.create_index(
            "ix_admin_passkey_credentials_credential_id",
            "admin_passkey_credentials",
            ["credential_id"],
            unique=True,
        )
    if not inspector.has_table("admin_passkey_challenges"):
        op.create_table(
            "admin_passkey_challenges",
            sa.Column("id", sa.String(length=64), primary_key=True),
            sa.Column("purpose", sa.String(length=20), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("challenge", sa.String(length=255), nullable=False),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            sa.Column("consumed_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_admin_passkey_challenges_user_id", "admin_passkey_challenges", ["user_id"])
        op.create_index("ix_admin_passkey_challenges_expires_at", "admin_passkey_challenges", ["expires_at"])


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("admin_passkey_challenges"):
        op.drop_table("admin_passkey_challenges")
    if inspector.has_table("admin_passkey_credentials"):
        op.drop_table("admin_passkey_credentials")
