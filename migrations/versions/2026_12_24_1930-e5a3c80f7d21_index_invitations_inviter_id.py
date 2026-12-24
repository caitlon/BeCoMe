"""index invitations inviter_id

Revision ID: e5a3c80f7d21
Revises: b4f81d6e2c95
Create Date: 2026-12-24 19:30:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5a3c80f7d21"
down_revision: str | Sequence[str] | None = "b4f81d6e2c95"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema.

    The index serves the CASCADE delete PostgreSQL runs on invitations when a user who sent
    some is deleted. It is built without CONCURRENTLY because the table is small; writes to
    invitations wait until the migration commits.
    """
    op.create_index(op.f("ix_invitations_inviter_id"), "invitations", ["inviter_id"], unique=False)


def downgrade() -> None:
    """Downgrade schema by dropping the index on invitations.inviter_id."""
    op.drop_index(op.f("ix_invitations_inviter_id"), table_name="invitations")
