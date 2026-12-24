"""BeCoMe calculation business logic service."""

import logging
from time import perf_counter
from typing import Any
from uuid import UUID

from sqlmodel import Session, select

from api.db.models import CalculationResult, ExpertOpinion, Project
from api.db.utils import utc_now
from api.services.base import BaseService
from src.calculators.become_calculator import BeCoMeCalculator
from src.models.become_result import BeCoMeResult
from src.models.expert_opinion import ExpertOpinion as DomainExpertOpinion
from src.models.fuzzy_number import FuzzyTriangleNumber

logger = logging.getLogger("api.service.calculation")


class CalculationService(BaseService):
    """Service for BeCoMe calculation operations."""

    def __init__(self, session: Session) -> None:
        """Initialize with database session.

        :param session: SQLModel session for database operations
        """
        super().__init__(session)
        self._calculator = BeCoMeCalculator()

    def get_result(self, project_id: UUID) -> CalculationResult | None:
        """Get calculation result for a project.

        :param project_id: Project UUID
        :return: CalculationResult if exists, None otherwise
        """
        statement = select(CalculationResult).where(CalculationResult.project_id == project_id)
        return self._session.exec(statement).first()

    def recalculate(self, project_id: UUID) -> CalculationResult | None:
        """Recalculate BeCoMe result for a project.

        Fetches all opinions, runs calculation, and saves result.
        If no opinions exist, deletes any existing result and returns None.

        :param project_id: Project UUID
        :return: CalculationResult if opinions exist, None otherwise
        """
        saved = self.stage_recalculation(project_id)
        self._session.commit()
        if saved is not None:
            self._session.refresh(saved)
        return saved

    def lock_project(self, project_id: UUID) -> bool:
        """Lock the project row for the rest of the caller's transaction.

        A writer that changes a project's opinions or members calls this before touching
        those rows, so it takes the project lock first, as ``ProjectService.delete_project``
        does; otherwise the two wait for each other's rows and deadlock.

        :param project_id: Project UUID
        :return: True when the project was found and locked, False when it no longer exists
        """
        # NO KEY UPDATE, not UPDATE: an opinion insert holds KEY SHARE on this row through its FK.
        locked = self._session.exec(
            select(Project).where(Project.id == project_id).with_for_update(key_share=True)
        ).first()
        return locked is not None

    def stage_recalculation(self, project_id: UUID) -> CalculationResult | None:
        """Recalculate a project's result inside the caller's transaction.

        Does what :meth:`recalculate` does but only flushes, so the caller commits
        together with its own changes (or rolls everything back).

        Locks the project row first, so concurrent recalculations of one project run one
        after another and none computes without an opinion another has just changed.

        :param project_id: Project UUID
        :return: CalculationResult if opinions exist, None otherwise
        """
        self.lock_project(project_id)
        start = perf_counter()
        opinions = self._get_opinions(project_id)

        if not opinions:
            self._stage_result_deletion(project_id)
            logger.info(
                "Recalculation cleared",
                extra={"event": "recalculation_cleared", "project_id": str(project_id)},
            )
            return None

        domain_opinions = [
            DomainExpertOpinion(
                expert_id=str(op.user_id),
                opinion=FuzzyTriangleNumber(
                    lower_bound=op.lower_bound,
                    peak=op.peak,
                    upper_bound=op.upper_bound,
                ),
            )
            for op in opinions
        ]

        result = self._calculator.calculate_compromise(domain_opinions)
        saved = self._stage_result(project_id=project_id, result=result)
        logger.info(
            "Recalculation completed",
            extra={
                "event": "recalculation_completed",
                "project_id": str(project_id),
                "num_experts": len(opinions),
                "duration_ms": round((perf_counter() - start) * 1000.0, 1),
            },
        )
        return saved

    def _get_opinions(self, project_id: UUID) -> list[ExpertOpinion]:
        """Get all opinions for a project."""
        statement = select(ExpertOpinion).where(ExpertOpinion.project_id == project_id)
        return list(self._session.exec(statement).all())

    def _stage_result(self, project_id: UUID, result: BeCoMeResult) -> CalculationResult:
        """Add or update calculation result, without committing.

        ``calculated_at`` says since when the stored numbers hold, so a recalculation that
        finds the same numbers leaves the row as it is.
        """
        values: dict[str, Any] = {
            "best_compromise_lower": result.best_compromise.lower_bound,
            "best_compromise_peak": result.best_compromise.peak,
            "best_compromise_upper": result.best_compromise.upper_bound,
            "arithmetic_mean_lower": result.arithmetic_mean.lower_bound,
            "arithmetic_mean_peak": result.arithmetic_mean.peak,
            "arithmetic_mean_upper": result.arithmetic_mean.upper_bound,
            "median_lower": result.median.lower_bound,
            "median_peak": result.median.peak,
            "median_upper": result.median.upper_bound,
            "max_error": result.max_error,
            "num_experts": result.num_experts,
        }
        db_result = self.get_result(project_id)
        if db_result is None:
            db_result = CalculationResult(project_id=project_id, **values)
        elif any(getattr(db_result, name) != value for name, value in values.items()):
            db_result.sqlmodel_update({**values, "calculated_at": utc_now()})

        self._session.add(db_result)
        self._session.flush()
        return db_result

    def _stage_result_deletion(self, project_id: UUID) -> None:
        """Delete calculation result if exists, without committing."""
        existing = self.get_result(project_id)
        if existing:
            self._session.delete(existing)
            self._session.flush()
