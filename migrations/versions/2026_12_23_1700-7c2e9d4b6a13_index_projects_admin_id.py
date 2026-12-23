"""index projects admin_id

Revision ID: 7c2e9d4b6a13
Revises: 3d7a9e5c1f42
Create Date: 2026-12-23 17:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7c2e9d4b6a13"
down_revision: str | Sequence[str] | None = "3d7a9e5c1f42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema.

    The index serves the lookup of the projects a user administers and the RESTRICT check
    PostgreSQL runs on projects when a user is deleted. It is built without CONCURRENTLY
    because the table is small; writes to projects wait until the migration commits.
    """
    op.create_index(op.f("ix_projects_admin_id"), "projects", ["admin_id"], unique=False)


def downgrade() -> None:
    """Downgrade schema by dropping the index on projects.admin_id."""
    op.drop_index(op.f("ix_projects_admin_id"), table_name="projects")
