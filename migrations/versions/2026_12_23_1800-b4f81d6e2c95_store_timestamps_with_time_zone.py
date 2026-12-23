"""store timestamps with time zone

Revision ID: b4f81d6e2c95
Revises: 7c2e9d4b6a13
Create Date: 2026-12-23 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4f81d6e2c95"
down_revision: str | Sequence[str] | None = "7c2e9d4b6a13"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Every datetime column of the models: (table, ((column, nullable), ...)).
_COLUMNS: tuple[tuple[str, tuple[tuple[str, bool], ...]], ...] = (
    ("users", (("created_at", False), ("email_verified_at", True))),
    ("projects", (("created_at", False), ("updated_at", False))),
    ("project_members", (("joined_at", False),)),
    ("invitations", (("created_at", False),)),
    ("expert_opinions", (("created_at", False), ("updated_at", False))),
    ("password_reset_tokens", (("created_at", False), ("expires_at", False), ("used_at", True))),
    (
        "email_verification_tokens",
        (("created_at", False), ("expires_at", False), ("used_at", True)),
    ),
    ("calculation_results", (("calculated_at", False),)),
)

_LOCK_TIMEOUT = "5s"


def _alter_columns(*, with_time_zone: bool) -> None:
    """Change the type of every listed column, reading the stored values as UTC.

    The lock timeout is reset to the session default afterwards, so later migrations of the
    same transaction are unaffected. The default is what was in force before: neither
    ``migrations/env.py`` nor an earlier migration changes it, and the reset needs no result
    read back, so it also works in offline mode.
    """
    postgresql = op.get_context().dialect.name == "postgresql"
    if postgresql:
        op.execute(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'")
    for table, columns in _COLUMNS:
        for column, nullable in columns:
            op.alter_column(
                table,
                column,
                existing_type=sa.DateTime(timezone=not with_time_zone),
                type_=sa.DateTime(timezone=with_time_zone),
                existing_nullable=nullable,
                postgresql_using=f"{column} AT TIME ZONE 'UTC'",
            )
    if postgresql:
        op.execute("SET LOCAL lock_timeout TO DEFAULT")


def upgrade() -> None:
    """Upgrade schema.

    The stored values were always UTC, and naming that zone keeps each instant whatever the
    session's TimeZone is. The change rewrites each table under an ACCESS EXCLUSIVE lock,
    which takes milliseconds at this size. While it waits for a table that a long transaction
    holds, requests queue behind it, so it waits at most the lock timeout for each table.
    If a lock is not granted in that time, the whole transaction rolls back and the deploy
    stops with the old version serving.
    """
    _alter_columns(with_time_zone=True)


def downgrade() -> None:
    """Downgrade schema back to naive UTC, without losing anything."""
    _alter_columns(with_time_zone=False)
