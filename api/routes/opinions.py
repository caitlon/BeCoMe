"""Expert opinion management routes.

Exception handling follows OCP: all exceptions are handled
by centralized middleware, routes focus on business logic only.
"""

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from api.current_user import CurrentUser
from api.dependencies import (
    MEMBER_REFUSALS,
    ProjectMember,
    get_calculation_service,
    get_opinion_service,
    get_project_membership_service,
    get_result_export_service,
)
from api.exceptions import OpinionNotFoundError, ProjectNotFoundError, ValuesOutOfRangeError
from api.middleware.rate_limit import LIMIT_STANDARD, LIMIT_WRITE, limiter
from api.openapi_responses import CSRF_REFUSED, RATE_LIMITED, UNREADABLE_BODY, Refusal, refusals
from api.pagination import PaginationParams
from api.schemas.calculation import CalculationResultResponse, FuzzyNumberOutput
from api.schemas.opinion import OpinionCreate, OpinionResponse
from api.services.agreement_level import derive_agreement
from api.services.calculation_service import CalculationService
from api.services.export.data import ExportFormat, ReportLang
from api.services.export.result_export_service import ResultExportService
from api.services.export.theme import ReportTheme
from api.services.likert_verdict import derive_verdict
from api.services.opinion_service import OpinionService
from api.services.project_membership_service import ProjectMembershipService

# Only refusals and reads live here. The upsert, delete, recalculation, and export
# events already come from opinion_service, calculation_service, and
# result_export_service.
logger = logging.getLogger("api.route.opinions")

router = APIRouter(prefix="/api/v1/projects", tags=["opinions"], responses=refusals(RATE_LIMITED))

_NOTHING_TO_EXPORT = "No calculation result to export"

# One schema per format of ExportFormat, the media types its renderers answer with.
_EXPORT_CONTENT: dict[str, dict[str, object]] = {
    media_type: {"schema": {"type": "string", "format": "binary"}}
    for media_type in ("application/pdf", "text/csv")
}


@router.get(
    "/{project_id}/opinions", summary="List project opinions", responses=refusals(*MEMBER_REFUSALS)
)
def list_opinions(
    project_id: UUID,
    project: ProjectMember,
    current_user: CurrentUser,
    opinion_service: Annotated[OpinionService, Depends(get_opinion_service)],
    membership_service: Annotated[
        ProjectMembershipService, Depends(get_project_membership_service)
    ],
    pagination: Annotated[PaginationParams, Depends()],
    for_assistant: Annotated[
        bool,
        Query(
            description=(
                "Return what the assistant may show the caller: opinions of users who "
                "objected to the assistant are left out, except the caller's own."
            )
        ),
    ] = False,
) -> list[OpinionResponse]:
    """Get opinions for a project. Only members can access.

    E-mail addresses are returned only to the project admin and on the caller's own row;
    every other row carries ``user_email: null``.

    :param project: Project (verified membership)
    :param current_user: Authenticated caller (whose own row is never hidden)
    :param opinion_service: Opinion service
    :param membership_service: Membership service (decides whether the caller is the admin)
    :param pagination: Bounded limit/offset (capped at MAX_PAGE_SIZE)
    :param for_assistant: Apply the assistant view described above
    :return: List of opinions with user details
    """
    opinions = opinion_service.get_opinions_for_project(
        project.id,
        limit=pagination.limit,
        offset=pagination.offset,
        assistant_viewer_id=current_user.id if for_assistant else None,
    )
    logger.debug(
        "Opinions listed",
        extra={
            "event": "opinions_listed",
            "project_id": str(project.id),
            "row_count": len(opinions),
        },
    )
    viewer_is_admin = membership_service.is_admin(project.id, current_user.id)
    return [
        OpinionResponse.from_model(
            item.opinion,
            item.user,
            show_email=viewer_is_admin or item.user.id == current_user.id,
        )
        for item in opinions
    ]


@router.post(
    "/{project_id}/opinions",
    status_code=status.HTTP_201_CREATED,
    summary="Submit or update opinion",
    responses=refusals(
        *MEMBER_REFUSALS, CSRF_REFUSED, UNREADABLE_BODY, ProjectNotFoundError, ValuesOutOfRangeError
    ),
)
@limiter.limit(LIMIT_WRITE)
def submit_opinion(
    request: Request,
    project_id: UUID,
    project: ProjectMember,
    data: OpinionCreate,
    current_user: CurrentUser,
    opinion_service: Annotated[OpinionService, Depends(get_opinion_service)],
    calculation_service: Annotated[CalculationService, Depends(get_calculation_service)],
) -> OpinionResponse:
    """Submit or update own opinion for a project.

    If opinion already exists, it will be updated. Auto-triggers recalculation.
    ValuesOutOfRangeError is handled by centralized exception middleware. Rate
    limited because each call also writes to the database and recomputes the result.

    :param request: FastAPI request (for rate limiting)
    :param project: Project (verified membership)
    :param data: Opinion data
    :param current_user: Authenticated user
    :param opinion_service: Opinion service
    :param calculation_service: Calculation service
    :return: Created or updated opinion
    """
    opinion_service.validate_values_in_range(project, data.lower_bound, data.peak, data.upper_bound)

    result = opinion_service.upsert_opinion(
        project_id=project.id,
        user_id=current_user.id,
        position=data.position,
        lower_bound=data.lower_bound,
        peak=data.peak,
        upper_bound=data.upper_bound,
        calculation_service=calculation_service,
    )

    return OpinionResponse.from_model(result.opinion, current_user, show_email=True)


@router.delete(
    "/{project_id}/opinions",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete own opinion",
    responses=refusals(*MEMBER_REFUSALS, CSRF_REFUSED, ProjectNotFoundError, OpinionNotFoundError),
)
@limiter.limit(LIMIT_WRITE)
def delete_opinion(
    request: Request,
    project_id: UUID,
    project: ProjectMember,
    current_user: CurrentUser,
    opinion_service: Annotated[OpinionService, Depends(get_opinion_service)],
    calculation_service: Annotated[CalculationService, Depends(get_calculation_service)],
) -> None:
    """Delete own opinion from a project. Auto-triggers recalculation.

    OpinionNotFoundError is handled by centralized exception middleware. Rate
    limited because each call also writes to the database and recomputes the result.

    :param request: FastAPI request (for rate limiting)
    :param project: Project (verified membership)
    :param current_user: Authenticated user
    :param opinion_service: Opinion service
    :param calculation_service: Calculation service
    """
    opinion_service.delete_opinion(project.id, current_user.id, calculation_service)


@router.get(
    "/{project_id}/result", summary="Get calculation result", responses=refusals(*MEMBER_REFUSALS)
)
def get_result(
    project_id: UUID,
    project: ProjectMember,
    calculation_service: Annotated[CalculationService, Depends(get_calculation_service)],
) -> CalculationResultResponse | None:
    """Get BeCoMe calculation result for a project.

    Returns None if no opinions have been submitted yet.

    :param project: Project (verified membership)
    :param calculation_service: Calculation service
    :return: Calculation result or None
    """
    result = calculation_service.get_result(project.id)
    logger.debug(
        "Result read",
        extra={
            "event": "result_read",
            "project_id": str(project.id),
            "has_result": bool(result),
        },
    )
    if not result:
        return None

    verdict = derive_verdict(
        project,
        result.best_compromise_lower,
        result.best_compromise_peak,
        result.best_compromise_upper,
    )
    return CalculationResultResponse(
        agreement_level=derive_agreement(project, result.max_error),
        best_compromise=FuzzyNumberOutput.from_bounds(
            result.best_compromise_lower,
            result.best_compromise_peak,
            result.best_compromise_upper,
        ),
        arithmetic_mean=FuzzyNumberOutput.from_bounds(
            result.arithmetic_mean_lower,
            result.arithmetic_mean_peak,
            result.arithmetic_mean_upper,
        ),
        median=FuzzyNumberOutput.from_bounds(
            result.median_lower,
            result.median_peak,
            result.median_upper,
        ),
        max_error=result.max_error,
        num_experts=result.num_experts,
        likert_value=verdict.value if verdict else None,
        likert_decision=verdict.decision if verdict else None,
        likert_recommendation=verdict.recommendation if verdict else None,
        calculated_at=result.calculated_at,
    )


@router.get(
    "/{project_id}/result/export",
    summary="Export calculation result as PDF or CSV",
    response_class=Response,
    responses={
        200: {"content": _EXPORT_CONTENT},
        **refusals(*MEMBER_REFUSALS, Refusal(404, _NOTHING_TO_EXPORT)),
    },
)
@limiter.limit(LIMIT_STANDARD)
def export_result(
    request: Request,
    project_id: UUID,
    project: ProjectMember,
    service: Annotated[ResultExportService, Depends(get_result_export_service)],
    export_format: Annotated[ExportFormat, Query(alias="format", description="File format")],
    lang: Annotated[ReportLang, Query(description="Report language")] = ReportLang.EN,
    theme: Annotated[
        ReportTheme, Query(description="Theme to render in, mirroring the interface")
    ] = ReportTheme.LIGHT,
) -> Response:
    """Export a project's BeCoMe result as a downloadable PDF or CSV file.

    Members only, with the same tenant-isolation guard as the result endpoint.
    Returns 404 when the project has no calculated result yet.

    :param request: FastAPI request (for rate limiting).
    :param project_id: Project UUID from the path.
    :param project: Project (verified membership).
    :param service: Result export service.
    :param export_format: Requested file format (the ``format`` query parameter).
    :param lang: Report language (defaults to English).
    :param theme: Theme to render in. Defaults to light: a document is the thing
        people print, and a dark page either eats toner or comes out of a driver
        with backgrounds off as pale text on white paper.
    :return: The rendered file as an attachment download.
    """
    exported = service.export(project, export_format, lang, theme)
    if exported is None:
        logger.warning(
            "Result export had nothing to export",
            extra={
                "event": "result_export_missing",
                "project_id": str(project.id),
                "format": export_format.value,
                "lang": lang.value,
                "theme": theme.value,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_NOTHING_TO_EXPORT,
        )
    return Response(
        content=exported.content,
        media_type=exported.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{exported.filename}"',
            # The report names every expert and prints their estimates, and the URL
            # is stable per project, format and theme. Left unsaid, whether it is
            # kept is decided by the browser's disk cache and by whatever proxy sits
            # in front of the API.
            "Cache-Control": "no-store",
        },
    )
