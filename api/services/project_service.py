"""Project business logic service."""

import logging
from uuid import UUID

from sqlmodel import func, select

from api.db.models import ExpertOpinion, MemberRole, Project, ProjectMember, User
from api.exceptions import (
    MemberNotFoundError,
    ScaleExcludesOpinionsError,
    ScaleRangeError,
)
from api.schemas.project import ProjectCreate, ProjectUpdate
from api.services.base import BaseService
from api.services.project_lock import lock_project_for
from api.services.query_helpers import select_membership

logger = logging.getLogger("api.service.project")


class ProjectService(BaseService):
    """Service for project CRUD operations.

    For membership operations, use ProjectMembershipService.
    For complex queries, use ProjectQueryService.
    """

    def create_project(self, user_id: UUID, data: ProjectCreate) -> Project:
        """Create a new project and add creator as admin.

        :param user_id: ID of the user creating the project
        :param data: Project creation data
        :return: Created Project instance
        """
        project = Project(
            name=data.name,
            description=data.description,
            admin_id=user_id,
            scale_min=data.scale_min,
            scale_max=data.scale_max,
            scale_unit=data.scale_unit,
        )
        self._session.add(project)
        self._session.flush()

        membership = ProjectMember(
            project_id=project.id,
            user_id=user_id,
            role=MemberRole.ADMIN,
        )
        self._session.add(membership)
        self._session.commit()
        self._session.refresh(project)
        logger.info(
            "Project created",
            extra={
                "event": "project_created",
                "project_id": str(project.id),
                "user_id": str(user_id),
            },
        )
        return project

    def get_project(self, project_id: UUID) -> Project | None:
        """Get project by ID.

        :param project_id: Project UUID
        :return: Project if found, None otherwise
        """
        return self._session.get(Project, project_id)

    def update_project(self, project_id: UUID, data: ProjectUpdate, *, admin_id: UUID) -> Project:
        """Update project fields.

        The project row stays locked until the commit, so no opinion is written while the
        stored ones are compared with a new scale.

        :param project_id: Project ID
        :param data: Fields to update (only non-None values applied)
        :param admin_id: Caller, who must still be the project's admin
        :return: Updated Project
        :raises ProjectNotFoundError: If the project or the caller's membership is gone
        :raises ProjectOwnershipChangedError: If the caller is no longer the project's admin
        :raises ScaleRangeError: If scale range becomes invalid
        :raises ScaleExcludesOpinionsError: If an existing opinion would fall outside the
            new scale range
        """
        project = lock_project_for(self._session, project_id, admin_id, admin=True)

        update_data = data.model_dump(exclude_unset=True)

        if "scale_min" in update_data or "scale_max" in update_data:
            self._check_scale_change(
                project,
                update_data.get("scale_min", project.scale_min),
                update_data.get("scale_max", project.scale_max),
            )

        if "name" in update_data:
            project.name = update_data["name"]
        if "description" in update_data:
            project.description = update_data["description"]
        if "scale_min" in update_data:
            project.scale_min = update_data["scale_min"]
        if "scale_max" in update_data:
            project.scale_max = update_data["scale_max"]
        if "scale_unit" in update_data:
            project.scale_unit = update_data["scale_unit"]

        saved = self._save_and_refresh(project)
        logger.info(
            "Project updated",
            extra={"event": "project_updated", "project_id": str(project_id)},
        )
        return saved

    def _check_scale_change(self, project: Project, new_min: float, new_max: float) -> None:
        """Refuse a scale range that is inverted or would leave an opinion outside it.

        :param project: Project whose scale is being changed
        :param new_min: Effective scale_min after the update
        :param new_max: Effective scale_max after the update
        :raises ScaleRangeError: If new_min >= new_max
        :raises ScaleExcludesOpinionsError: If the range changes and an existing opinion
            would fall outside it
        """
        if new_min >= new_max:
            msg = f"scale_min ({new_min}) must be less than scale_max ({new_max})"
            raise ScaleRangeError(msg)

        # Only a real change is checked: a project that already holds out-of-range
        # opinions from before this guard must still accept a PATCH that echoes its
        # unchanged scale together with, say, a new name.
        if new_min != project.scale_min or new_max != project.scale_max:
            # The DB keeps lower_bound <= peak <= upper_bound, so the outer bounds decide.
            # Inclusive, as OpinionService.validate_values_in_range.
            outside = self._session.exec(
                select(ExpertOpinion.id)
                .where(
                    ExpertOpinion.project_id == project.id,
                    (ExpertOpinion.lower_bound < new_min) | (ExpertOpinion.upper_bound > new_max),
                )
                .limit(1)
            ).first()
            if outside is not None:
                msg = f"opinions fall outside the scale {new_min}..{new_max}"
                raise ScaleExcludesOpinionsError(msg)

    def delete_project(self, project_id: UUID, *, admin_id: UUID) -> None:
        """Delete project and all related data (cascade).

        :param project_id: Project ID
        :param admin_id: Caller, who must still be the project's admin
        :raises ProjectNotFoundError: If the project or the caller's membership is gone
        :raises ProjectOwnershipChangedError: If the caller is no longer the project's admin
        """
        # An opinion write locks the project row before the result row, so the delete
        # takes the project first too; otherwise it deletes the result, then waits for
        # the project, and the two transactions deadlock.
        project = lock_project_for(self._session, project_id, admin_id, admin=True, deleting=True)

        self.stage_deletion(project)
        self._session.commit()
        self.log_project_deleted(project_id)

    def stage_deletion(self, project: Project) -> None:
        """Delete a locked project and what belongs to it, inside the caller's transaction.

        :param project: Project the caller holds locked FOR UPDATE
        """
        self._session.delete(project)
        self._session.flush()

    @staticmethod
    def log_project_deleted(project_id: UUID) -> None:
        """Record a deletion, once it is committed.

        :param project_id: Deleted project
        """
        logger.info(
            "Project deleted",
            extra={"event": "project_deleted", "project_id": str(project_id)},
        )

    def get_member_count(self, project_id: UUID) -> int:
        """Get number of members in a project.

        :param project_id: Project ID
        :return: Member count
        """
        statement = (
            select(func.count())
            .select_from(ProjectMember)
            .where(ProjectMember.project_id == project_id)
        )
        return self._session.exec(statement).one()

    def get_owned_projects(self, user_id: UUID) -> list[Project]:
        """Get all projects the user owns (is admin of).

        :param user_id: User ID
        :return: Projects whose admin is the user
        """
        statement = select(Project).where(Project.admin_id == user_id)
        return list(self._session.exec(statement).all())

    def transfer_ownership(
        self, project_id: UUID, new_admin_id: UUID, *, admin_id: UUID
    ) -> Project:
        """Transfer project ownership to another member.

        The project row is locked first, as a project deletion and the opinion and member
        writers do, so a transfer cannot deadlock against them over the project and its
        member rows. The project and the caller's membership are read under that lock,
        because a transfer that committed while this one waited has changed the owner the
        caller was authorized as. :meth:`stage_transfer` then writes both ownership sources.

        :param project_id: Project to transfer
        :param new_admin_id: User ID of the member to promote to admin
        :param admin_id: Caller, who must still be the project's admin
        :return: Updated project
        :raises ProjectNotFoundError: If the project or the caller's membership is gone
        :raises ProjectOwnershipChangedError: If the caller is no longer the project's admin
        :raises MemberNotFoundError: If the target user is not a project member, or is
            one of the demo accounts (see ``User.is_demo``)
        """
        project = lock_project_for(self._session, project_id, admin_id, admin=True)
        new_admin_membership = self._session.exec(
            select_membership(project.id, new_admin_id)
        ).first()
        new_admin = self._session.get(User, new_admin_id)
        # A demo account can never log in, so handing it the project would stand up an
        # admin nobody can reach: delete, patch, invite, remove-member, and transfer-back
        # all lock up. It would also later block the demo pool's own downgrade, which
        # cannot delete a user still referenced by projects.admin_id. Treated the same
        # as a non-member on purpose, so a demo account cannot be told apart from one.
        if not new_admin_membership or new_admin is None or new_admin.is_demo:
            raise MemberNotFoundError(
                f"User {new_admin_id} is not a member of project {project.id}"
            )

        old_admin_id = self.stage_transfer(project, new_admin_membership)
        self._session.commit()
        self._session.refresh(project)
        self.log_ownership_transferred(project.id, old_admin_id, new_admin_id)
        return project

    def stage_transfer(self, project: Project, new_admin_membership: ProjectMember) -> UUID:
        """Hand a locked project to one of its members, inside the caller's transaction.

        Keeps both ownership sources in sync: ``Project.admin_id`` and the ``ProjectMember``
        role rows. The new owner becomes admin and the former owner is demoted to expert.
        The order of the writes matters. The old owner is demoted and flushed before the
        new one is promoted, so the project never has two admin rows at once, which keeps
        it valid under a database rule of one admin per project: the ORM would otherwise
        send both role updates in primary-key order.

        :param project: Project the caller holds locked, with its owner as read under the lock
        :param new_admin_membership: Membership of the new admin in this project
        :return: ID of the former admin
        """
        old_admin_id = project.admin_id
        old_admin_membership = self._session.exec(
            select_membership(project.id, old_admin_id)
        ).first()

        if old_admin_membership:
            old_admin_membership.role = MemberRole.EXPERT
            self._session.add(old_admin_membership)
            self._session.flush()
        project.admin_id = new_admin_membership.user_id
        new_admin_membership.role = MemberRole.ADMIN
        self._session.add(project)
        self._session.add(new_admin_membership)
        self._session.flush()
        return old_admin_id

    @staticmethod
    def log_ownership_transferred(project_id: UUID, old_admin_id: UUID, new_admin_id: UUID) -> None:
        """Record a transfer of ownership, once it is committed.

        :param project_id: Project handed over
        :param old_admin_id: Former admin
        :param new_admin_id: Present admin
        """
        logger.info(
            "Project ownership transferred",
            extra={
                "event": "ownership_transferred",
                "project_id": str(project_id),
                "old_admin_id": str(old_admin_id),
                "new_admin_id": str(new_admin_id),
            },
        )
