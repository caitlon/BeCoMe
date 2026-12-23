"""Assemble and render a project's BeCoMe result as a downloadable file."""

import logging
import re
import unicodedata
from time import perf_counter
from uuid import UUID

from sqlmodel import select

from api.db.models import CalculationResult, Project, User
from api.db.utils import utc_now
from api.services.agreement_level import derive_agreement
from api.services.base import BaseService
from api.services.export.data import (
    ExportedFile,
    ExportFormat,
    FuzzyTriple,
    OpinionRow,
    ReportLang,
    ResultExportData,
)
from api.services.export.labels import get_labels
from api.services.export.renderers import get_renderer
from api.services.export.theme import ReportTheme
from api.services.likert_verdict import derive_verdict
from api.services.opinion_service import OpinionService

logger = logging.getLogger("api.service.result_export")

_SLUG_RE = re.compile(r"[^a-z0-9]+")


class ResultExportService(BaseService):
    """Render a project's cached calculation result as PDF or CSV.

    Loading mirrors the GDPR export's join discipline: the result is one query
    and the opinions (with their users) are one joined query, so an export never
    lazy-loads relationships per row.
    """

    def export(
        self,
        project: Project,
        export_format: ExportFormat,
        lang: ReportLang,
        theme: ReportTheme = ReportTheme.LIGHT,
    ) -> ExportedFile | None:
        """Render the project's result, or None when nothing is computed yet.

        :param project: Project the caller is already authorized to read.
        :param export_format: Requested file format (PDF or CSV).
        :param lang: Report language.
        :param theme: Theme to draw the report in. Light by default so that a
            link, an integration or a future mail-out gets the printable one
            without having to ask.
        :return: The rendered file, or None when the project has no result.
        """
        result = self._get_result(project.id)
        if result is None:
            return None
        start = perf_counter()
        data = self._assemble(project, result)
        renderer = get_renderer(export_format, theme)
        content = renderer.render(data, get_labels(lang))
        filename = f"{self._slug(project.name)}-results.{renderer.extension}"
        logger.info(
            "Result export generated",
            extra={
                "event": "result_export_generated",
                "project_id": str(project.id),
                "format": export_format.value,
                "num_experts": data.num_experts,
                "duration_ms": round((perf_counter() - start) * 1000.0, 1),
            },
        )
        return ExportedFile(content=content, media_type=renderer.media_type, filename=filename)

    def _get_result(self, project_id: UUID) -> CalculationResult | None:
        """Load the cached calculation result for a project, if any."""
        statement = select(CalculationResult).where(CalculationResult.project_id == project_id)
        return self._session.exec(statement).first()

    def _assemble(self, project: Project, result: CalculationResult) -> ResultExportData:
        """Build the render-ready data structure from ORM rows."""
        opinions = OpinionService(self._session).get_opinions_for_project(project.id)
        rows = tuple(
            OpinionRow(
                expert_name=self._full_name(item.user),
                position=item.opinion.position,
                lower=item.opinion.lower_bound,
                peak=item.opinion.peak,
                upper=item.opinion.upper_bound,
            )
            for item in opinions
        )
        verdict = derive_verdict(
            project,
            result.best_compromise_lower,
            result.best_compromise_peak,
            result.best_compromise_upper,
        )
        return ResultExportData(
            project_name=project.name,
            project_description=project.description,
            scale_min=project.scale_min,
            scale_max=project.scale_max,
            scale_unit=project.scale_unit,
            generated_at=utc_now(),
            num_experts=result.num_experts,
            max_error=result.max_error,
            agreement=derive_agreement(project, result.max_error),
            best_compromise=FuzzyTriple(
                result.best_compromise_lower,
                result.best_compromise_peak,
                result.best_compromise_upper,
            ),
            arithmetic_mean=FuzzyTriple(
                result.arithmetic_mean_lower,
                result.arithmetic_mean_peak,
                result.arithmetic_mean_upper,
            ),
            median=FuzzyTriple(result.median_lower, result.median_peak, result.median_upper),
            likert_value=verdict.likert_value if verdict else None,
            likert_decision=verdict.decision_text if verdict else None,
            opinions=rows,
        )

    @staticmethod
    def _full_name(user: User) -> str:
        """Return the expert's display name from their profile."""
        return f"{user.first_name} {user.last_name}".strip()

    @staticmethod
    def _slug(name: str) -> str:
        """Turn a project name into an ASCII, filename-safe slug.

        Accented letters keep their base letter (an e with a caron becomes e);
        letters with no ASCII base become separators, like punctuation.
        """
        base = "".join(
            ch for ch in unicodedata.normalize("NFKD", name) if not unicodedata.combining(ch)
        )
        slug = _SLUG_RE.sub("-", base.lower()).strip("-")
        return slug or "project"
