"""Expert opinion business logic service."""

import logging
from uuid import UUID

from sqlmodel import col, or_, select

from api.db.models import ExpertOpinion, Project, User
from api.exceptions import OpinionNotFoundError, ProjectNotFoundError, ValuesOutOfRangeError
from api.schemas.internal import OpinionWithUser, UpsertResult
from api.services.base import BaseService
from api.services.calculation_service import CalculationService
from api.services.project_lock import lock_project_for

logger = logging.getLogger("api.service.opinion")


class OpinionService(BaseService):
    """Service for expert opinion operations."""

    def get_opinions_for_project(
        self,
        project_id: UUID,
        limit: int | None = None,
        offset: int = 0,
        *,
        assistant_viewer_id: UUID | None = None,
    ) -> list[OpinionWithUser]:
        """Get opinions for a project with user details.

        :param project_id: Project UUID
        :param limit: Max rows to return; ``None`` returns every opinion (the
            aggregation and export paths need to see all experts).
        :param offset: Rows to skip when a limit is set.
        :param assistant_viewer_id: When set, the list is what the assistant may show
            this user: opinions of users who objected to the assistant are left out,
            except the viewer's own. The filter runs in SQL, before ``limit`` and
            ``offset``, so pages stay full and consistent.
        :return: List of OpinionWithUser instances ordered by creation date
        """
        statement = (
            select(ExpertOpinion, User)
            .join(User, ExpertOpinion.user_id == User.id)  # type: ignore[arg-type]
            .where(ExpertOpinion.project_id == project_id)
            .order_by(col(ExpertOpinion.created_at))
        )
        if assistant_viewer_id is not None:
            statement = statement.where(
                or_(col(User.assistant_objection).is_(False), User.id == assistant_viewer_id)
            )
        if limit is not None:
            statement = statement.limit(limit).offset(offset)
        results = self._session.exec(statement).all()
        return [OpinionWithUser(opinion=opinion, user=user) for opinion, user in results]

    def get_user_opinion(self, project_id: UUID, user_id: UUID) -> ExpertOpinion | None:
        """Get user's opinion for a project.

        :param project_id: Project UUID
        :param user_id: User UUID
        :return: Opinion if exists, None otherwise
        """
        statement = select(ExpertOpinion).where(
            ExpertOpinion.project_id == project_id,
            ExpertOpinion.user_id == user_id,
        )
        return self._session.exec(statement).first()

    def upsert_opinion(
        self,
        project_id: UUID,
        user_id: UUID,
        position: str,
        lower_bound: float,
        peak: float,
        upper_bound: float,
        calculation_service: CalculationService | None = None,
    ) -> UpsertResult:
        """Create or update user's opinion for a project.

        When a calculation service is given, the project's result is recalculated in the
        same transaction, so a failure leaves both the opinion and the result untouched.
        The project row is locked before the opinion, in the order a project deletion takes
        them, and under that lock the user's membership and the values against the
        project's scale are checked.

        :param project_id: Project UUID
        :param user_id: User UUID
        :param position: Expert's position/role
        :param lower_bound: Fuzzy number lower bound
        :param peak: Fuzzy number peak
        :param upper_bound: Fuzzy number upper bound
        :param calculation_service: Recalculates the project's result with the new opinion
        :return: UpsertResult with opinion and creation flag
        :raises ProjectNotFoundError: If the project or the user's membership is gone
        :raises ValuesOutOfRangeError: If any value is outside the project's scale
        """
        project = lock_project_for(self._session, project_id, user_id, admin=False)
        self.validate_values_in_range(project, lower_bound, peak, upper_bound)
        existing = self.get_user_opinion(project_id, user_id)

        if existing:
            existing.position = position
            existing.lower_bound = lower_bound
            existing.peak = peak
            existing.upper_bound = upper_bound
            opinion = existing
            is_new = False
        else:
            opinion = ExpertOpinion(
                project_id=project_id,
                user_id=user_id,
                position=position,
                lower_bound=lower_bound,
                peak=peak,
                upper_bound=upper_bound,
            )
            is_new = True

        self._session.add(opinion)
        self._session.flush()
        if calculation_service is not None:
            calculation_service.stage_recalculation(project_id)
        self._session.commit()
        self._session.refresh(opinion)
        result = UpsertResult(opinion=opinion, is_new=is_new)

        logger.info(
            "Opinion upserted",
            extra={
                "event": "opinion_upserted",
                "project_id": str(project_id),
                "user_id": str(user_id),
                "is_new": result.is_new,
            },
        )
        return result

    def delete_opinion(
        self,
        project_id: UUID,
        user_id: UUID,
        calculation_service: CalculationService | None = None,
    ) -> None:
        """Delete user's opinion for a project.

        When a calculation service is given, the project's result is recalculated in the
        same transaction, so a failure leaves both the opinion and the result untouched.
        The project row is locked before the opinion, in the order a project deletion takes them.

        :param project_id: Project UUID
        :param user_id: User UUID
        :param calculation_service: Recalculates the project's result without the opinion
        :raises ProjectNotFoundError: If the project was deleted before it could be locked
        :raises OpinionNotFoundError: If opinion doesn't exist
        """
        if calculation_service is not None and not calculation_service.lock_project(project_id):
            raise ProjectNotFoundError("Project not found")
        opinion = self.get_user_opinion(project_id, user_id)
        if not opinion:
            raise OpinionNotFoundError("Opinion not found")

        self._session.delete(opinion)
        self._session.flush()
        if calculation_service is not None:
            calculation_service.stage_recalculation(project_id)
        self._session.commit()
        logger.info(
            "Opinion deleted",
            extra={
                "event": "opinion_deleted",
                "project_id": str(project_id),
                "user_id": str(user_id),
            },
        )

    def validate_values_in_range(
        self,
        project: Project,
        lower_bound: float,
        peak: float,
        upper_bound: float,
    ) -> None:
        """Validate that all values are within project scale.

        :param project: Project with scale configuration
        :param lower_bound: Lower bound value
        :param peak: Peak value
        :param upper_bound: Upper bound value
        :raises ValuesOutOfRangeError: If any value is outside project scale
        """
        values = [lower_bound, peak, upper_bound]
        for value in values:
            if not (project.scale_min <= value <= project.scale_max):
                raise ValuesOutOfRangeError(
                    f"All values must be within project scale "
                    f"[{project.scale_min}, {project.scale_max}]"
                )
