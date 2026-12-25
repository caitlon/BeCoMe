"""The project row lock of a write, and the second look at the caller under it.

The access check of a request runs before the route, so another request can change what the check
saw before the write. The write reads the project and the membership again here, in the transaction
that writes.
"""

from uuid import UUID

from sqlmodel import Session, select

from api.db.models import MemberRole, Project
from api.exceptions import ProjectNotFoundError, ProjectOwnershipChangedError
from api.services.query_helpers import select_membership


def lock_project_for(
    session: Session,
    project_id: UUID,
    user_id: UUID,
    *,
    admin: bool,
    deleting: bool = False,
) -> Project:
    """Lock the project row and check again that the caller may write to the project.

    A write calls this before any other read. The lock lasts until the caller's transaction
    ends, and both rows are read from the database even when the session already holds them.

    :param session: Session of the transaction that writes
    :param project_id: Project to lock
    :param user_id: Caller of the request
    :param admin: True for a write that only the project's admin may make
    :param deleting: True for the deletion of the project
    :return: The locked project
    :raises ProjectNotFoundError: If the project or the caller's membership is gone
    :raises ProjectOwnershipChangedError: If ``admin`` is set and the caller is no longer the
        project's admin
    """
    # NO KEY UPDATE, not UPDATE: an opinion insert holds KEY SHARE on this row through its FK.
    # A deletion removes the row, so it takes UPDATE.
    project = session.exec(
        select(Project)
        .where(Project.id == project_id)
        .with_for_update(key_share=not deleting)
        .execution_options(populate_existing=True)
    ).first()
    membership = session.exec(
        select_membership(project_id, user_id).execution_options(populate_existing=True)
    ).first()
    if project is None or membership is None:
        raise ProjectNotFoundError("Project not found")
    if admin and (membership.role != MemberRole.ADMIN or project.admin_id != user_id):
        raise ProjectOwnershipChangedError(
            f"User {user_id} is no longer the admin of project {project_id}"
        )
    return project
