"""The deletion of an account and of what goes with it, in one database transaction."""

import logging
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import union
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, or_, select

from api.db.models import ExpertOpinion, Invitation, Project, ProjectMember, User
from api.exceptions import AccountHasOwnedProjectsError, InvalidProjectDispositionError
from api.schemas.auth import ProjectDisposition
from api.services.base import BaseService
from api.services.calculation_service import CalculationService
from api.services.project_lock import lock_projects
from api.services.project_membership_service import ProjectMembershipService
from api.services.project_service import ProjectService
from api.services.query_helpers import select_membership
from api.services.user_cache import UserCacheStore

logger = logging.getLogger("api.service.account_deletion")


class AccountDeletionService(BaseService):
    """Service for the erasure of an account's data in the database."""

    def __init__(self, session: Session, user_cache: UserCacheStore | None = None) -> None:
        """Initialize with a DB session and an optional user cache.

        :param session: SQLModel session for database operations.
        :param user_cache: Cache to invalidate after the deletion; ``None`` disables it.
        """
        super().__init__(session)
        self._user_cache = user_cache

    def check_dispositions(self, user_id: UUID, dispositions: Sequence[ProjectDisposition]) -> None:
        """Refuse what :meth:`delete` would refuse, without a lock and before anything changes.

        The rows can change after this check, so :meth:`delete` runs it again under its locks.
        The connection goes back to the pool, whatever the outcome.

        :param user_id: Account to delete
        :param dispositions: One for each project the account owns
        :raises AccountHasOwnedProjectsError: If the dispositions do not name each owned
            project exactly once
        :raises InvalidProjectDispositionError: If a transfer target is not another member
        """
        try:
            owned = ProjectService(self._session).get_owned_projects(user_id)
            self._checked(user_id, dispositions, {project.id: project for project in owned})
        finally:
            self.release_connection()

    def delete(self, user_id: UUID, dispositions: Sequence[ProjectDisposition]) -> str | None:
        """Delete an account, after handing over or deleting every project it owns.

        All of it is one transaction: a refusal, or a failure before the commit is applied,
        changes nothing. Every project the account touches is locked first, in id order, and
        then the account's row FOR UPDATE, after which no row that refers to the account can
        be added. The dispositions are checked under these locks. The account's opinions go
        with it (FK cascade), and the result of every remaining project that had one is
        recalculated.

        The log records are written after the commit, the connection goes back to the pool
        and the cached snapshot of the account is dropped. Stored files and tokens are the
        caller's. An account that is already gone ends the call.

        A commit can go through and still raise, so after such an error the account's row is
        read back, and the deletion counts as made when the row is gone.

        :param user_id: Account to delete
        :param dispositions: One for each project the account owns
        :return: Photo key the row held when it was removed, or None when it held none or
            was already gone
        :raises AccountHasOwnedProjectsError: If the dispositions do not name each owned
            project exactly once
        :raises InvalidProjectDispositionError: If a transfer target is not another member
        """
        deleted_ids = {d.project_id for d in dispositions if d.action == "delete"}
        try:
            row, projects = self._lock(user_id, deleted_ids)
            if row is None:
                self._session.rollback()
                return None
            photo_key = row.photo_url
            # Read under the locks: a listed project takes a new opinion until its row is
            # locked, and the deletion of the account removes the rows.
            with_opinion = set(
                self._session.scalars(
                    select(ExpertOpinion.project_id).where(ExpertOpinion.user_id == user_id)
                ).all()
            )
            transfers, deletions = self._checked(user_id, dispositions, projects)

            project_service = ProjectService(self._session)
            for project, membership in transfers:
                project_service.stage_transfer(project, membership)
            for project in deletions:
                project_service.stage_deletion(project)
            # Read before the commit, which expires what the session has loaded.
            transferred = [(project.id, membership.user_id) for project, membership in transfers]
            self._session.delete(row)
            self._session.flush()
            calculation_service = CalculationService(self._session)
            for project_id in sorted(with_opinion - deleted_ids):
                calculation_service.stage_recalculation(project_id)
            try:
                self._session.commit()
            except SQLAlchemyError as error:
                if not self._commit_went_through(user_id, error):
                    raise
        except Exception:
            # The caller goes on with this session, which a failed flush leaves unusable
            # until it is rolled back.
            self._session.rollback()
            raise

        for project_id, new_admin_id in transferred:
            project_service.log_ownership_transferred(project_id, user_id, new_admin_id)
        for project_id in deleted_ids:
            project_service.log_project_deleted(project_id)
        logger.info("User deleted", extra={"event": "user_deleted", "user_id": str(user_id)})
        self._drop_cached(user_id)
        return photo_key

    def _drop_cached(self, user_id: UUID) -> None:
        """Give the connection back, then drop the cached snapshot of the account."""
        self.release_connection()
        if self._user_cache is not None:
            self._user_cache.invalidate(user_id)

    def _commit_went_through(self, user_id: UUID, commit_error: SQLAlchemyError) -> bool:
        """Say whether the account is gone after a commit that raised.

        The row is read under a lock, because the server can still be applying a commit whose
        connection was lost: an unlocked read would still show the row. When the database
        cannot answer, the cached snapshot is dropped, so that the tokens of an account that
        may be gone are checked against the database.

        :param user_id: Account whose deletion was committed
        :param commit_error: What the commit raised
        :return: False when the row is there or cannot be read
        """
        statement = select(User.id).where(User.id == user_id).with_for_update(key_share=True)
        try:
            self._session.close()
            gone = self._session.exec(statement).first() is None
            self._session.close()
        except SQLAlchemyError:
            logger.exception(
                "Account deletion could not be confirmed",
                extra={"event": "account_deletion_unconfirmed", "user_id": str(user_id)},
            )
            self._drop_cached(user_id)
            return False
        if gone:
            logger.warning(
                "Account was deleted although the commit raised",
                extra={"event": "account_deletion_commit_doubtful", "user_id": str(user_id)},
                exc_info=commit_error,
            )
        return gone

    def _lock(
        self, user_id: UUID, deleted_ids: set[UUID]
    ) -> tuple[User | None, dict[UUID, Project]]:
        """Lock the projects the account touches, then the account's row.

        The list of projects is read again under the row lock. A project that joined it in
        between is not locked, and locking it now would break the id order, so the locks are
        given up and taken again. Each such round needs another request to have committed
        a change in between.

        :param user_id: Account to delete
        :param deleted_ids: Projects the request deletes
        :return: The locked row, None when the account is gone, and the locked projects
        """
        while True:
            projects = lock_projects(
                self._session, self._related_ids(user_id), deleting=deleted_ids
            )
            row = self._session.exec(
                select(User)
                .where(User.id == user_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).first()
            # A statement of its own: one that waited for a lock keeps the snapshot it had.
            if row is None or self._related_ids(user_id) <= projects.keys():
                return row, projects
            self._session.rollback()

    def _related_ids(self, user_id: UUID) -> set[UUID]:
        """Read the projects the account owns, belongs to, or has an opinion or invitation in."""
        statement = union(
            select(Project.id).where(Project.admin_id == user_id),
            select(ProjectMember.project_id).where(ProjectMember.user_id == user_id),
            select(ExpertOpinion.project_id).where(ExpertOpinion.user_id == user_id),
            select(Invitation.project_id).where(
                or_(col(Invitation.invitee_id) == user_id, col(Invitation.inviter_id) == user_id)
            ),
        )
        return set(self._session.scalars(statement).all())

    def _checked(
        self,
        user_id: UUID,
        dispositions: Sequence[ProjectDisposition],
        projects: dict[UUID, Project],
    ) -> tuple[list[tuple[Project, ProjectMember]], list[Project]]:
        """Check the dispositions against the owned projects and the new admins.

        :param user_id: Account to delete
        :param dispositions: What the request says about each owned project
        :param projects: The projects by id, locked when the result is used to write
        :return: The transfers, each with the new admin's membership, and the deletions
        :raises AccountHasOwnedProjectsError: If the dispositions do not name each owned
            project exactly once
        :raises InvalidProjectDispositionError: If a transfer target is not another member
        """
        owned_ids = {project.id for project in projects.values() if project.admin_id == user_id}
        if {d.project_id for d in dispositions} != owned_ids or len(dispositions) != len(owned_ids):
            raise AccountHasOwnedProjectsError(
                "Provide a disposition (transfer or delete) for each project you own."
            )

        membership_service = ProjectMembershipService(self._session)
        transfers: list[tuple[Project, ProjectMember]] = []
        deletions: list[Project] = []
        for d in dispositions:
            if d.action == "delete":
                deletions.append(projects[d.project_id])
                continue
            if d.new_admin_id is None or d.new_admin_id == user_id:
                raise InvalidProjectDispositionError(
                    "A transfer must name another member as the new admin."
                )
            membership = self._session.exec(select_membership(d.project_id, d.new_admin_id)).first()
            # A demo account is a member of every example project. It is refused like a
            # non-member, for the reason ProjectService.transfer_ownership gives.
            if membership is None or membership_service.is_demo_account(d.new_admin_id):
                raise InvalidProjectDispositionError(
                    "The new admin must be a member of the project."
                )
            transfers.append((projects[d.project_id], membership))
        return transfers, deletions
