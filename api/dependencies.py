"""Centralized FastAPI dependencies for service factories and authorization.

This module provides:
- Dependency injection factories following DIP
- Authorization dependencies following DRY (single parameterized class)
"""

import logging
from enum import StrEnum
from functools import lru_cache
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, HTTPException, status

from api.config import get_settings
from api.current_user import SIGNED_IN, CurrentUser
from api.db.models import Project
from api.db.session import DbSession
from api.openapi_responses import Refusal
from api.services.account_deletion_service import AccountDeletionService
from api.services.calculation_service import CalculationService
from api.services.data_export_service import DataExportService
from api.services.email.base import EmailLanguage, EmailSender
from api.services.email.console_email_sender import ConsoleEmailSender
from api.services.email.resend_email_sender import ResendEmailSender
from api.services.email_policy import EmailAddressPolicy
from api.services.email_verification_service import EmailVerificationService
from api.services.example_project_service import ExampleProjectService
from api.services.export.result_export_service import ResultExportService
from api.services.invitation_service import InvitationService
from api.services.opinion_service import OpinionService
from api.services.password_reset_service import PasswordResetService
from api.services.project_membership_service import ProjectMembershipService
from api.services.project_query_service import ProjectQueryService
from api.services.project_service import ProjectService
from api.services.registration_service import RegistrationService
from api.services.storage.base import StorageService
from api.services.storage.exceptions import StorageConfigurationError
from api.services.storage.railway_bucket_storage_service import RailwayBucketStorageService
from api.services.turnstile_service import (
    CloudflareTurnstileVerifier,
    DisabledTurnstileVerifier,
    TurnstileVerifier,
)
from api.services.user_cache import UserCacheStore, get_user_cache
from api.services.user_service import UserService
from src.calculators.become_calculator import BeCoMeCalculator

logger = logging.getLogger("api.security")

# One text for a missing project and for one the caller is no member of.
_PROJECT_NOT_FOUND_DETAIL = "Project not found"
_ADMIN_ONLY_DETAIL = "Only project admin can perform this action"

# What the routes that take ProjectMember and ProjectAdmin can answer before they run.
MEMBER_REFUSALS = (*SIGNED_IN, Refusal(404, _PROJECT_NOT_FOUND_DETAIL))
ADMIN_REFUSALS = (*MEMBER_REFUSALS, Refusal(403, _ADMIN_ONLY_DETAIL))

# Bounds on the untrusted Accept-Language header: whatever lies past them is never read.
_LANGUAGE_HEADER_MAX_CHARS = 200
_LANGUAGE_HEADER_MAX_RANGES = 10
_SUPPORTED_EMAIL_LANGUAGES: dict[str, EmailLanguage] = {"en": "en", "cs": "cs"}

# --- Calculator Factories ---


def get_calculator() -> BeCoMeCalculator:
    """Create BeCoMeCalculator instance.

    Factory function for dependency injection, allowing easy
    substitution in tests.

    :return: BeCoMeCalculator instance
    """
    return BeCoMeCalculator()


# --- Service Factories ---


def get_user_service(
    session: DbSession,
    cache: Annotated[UserCacheStore, Depends(get_user_cache)],
) -> UserService:
    """Create UserService instance."""
    return UserService(session, cache)


def get_account_deletion_service(
    session: DbSession,
    cache: Annotated[UserCacheStore, Depends(get_user_cache)],
) -> AccountDeletionService:
    """Create AccountDeletionService instance."""
    return AccountDeletionService(session, cache)


def get_project_service(session: DbSession) -> ProjectService:
    """Create ProjectService instance."""
    return ProjectService(session)


def get_project_membership_service(
    session: DbSession,
) -> ProjectMembershipService:
    """Create ProjectMembershipService instance."""
    return ProjectMembershipService(session)


def get_project_query_service(
    session: DbSession,
) -> ProjectQueryService:
    """Create ProjectQueryService instance."""
    return ProjectQueryService(session)


def get_opinion_service(session: DbSession) -> OpinionService:
    """Create OpinionService instance."""
    return OpinionService(session)


def get_calculation_service(
    session: DbSession,
) -> CalculationService:
    """Create CalculationService instance."""
    return CalculationService(session)


def get_example_project_service(
    session: DbSession,
) -> ExampleProjectService:
    """Create ExampleProjectService instance."""
    return ExampleProjectService(session)


def get_data_export_service(
    session: DbSession,
) -> DataExportService:
    """Create DataExportService instance."""
    return DataExportService(session)


def get_result_export_service(
    session: DbSession,
) -> ResultExportService:
    """Create ResultExportService instance."""
    return ResultExportService(session)


def get_invitation_service(session: DbSession) -> InvitationService:
    """Create InvitationService instance."""
    return InvitationService(session)


def get_password_reset_service(
    session: DbSession,
    cache: Annotated[UserCacheStore, Depends(get_user_cache)],
) -> PasswordResetService:
    """Create PasswordResetService instance."""
    return PasswordResetService(session, cache)


def get_email_verification_service(
    session: DbSession,
    cache: Annotated[UserCacheStore, Depends(get_user_cache)],
) -> EmailVerificationService:
    """Create EmailVerificationService instance."""
    return EmailVerificationService(session, cache)


def get_registration_service(
    users: Annotated[UserService, Depends(get_user_service)],
) -> RegistrationService:
    """Create RegistrationService instance."""
    return RegistrationService(users)


def get_email_service() -> EmailSender:
    """Create the email sender for the configured provider.

    Always returns a usable sender: when the HTTP provider is selected and
    configured it sends for real; otherwise it falls back to the console sender
    that logs the link. The forgot-password flow must never 503 (that would leak
    account existence), so there is no None / unconfigured branch here.

    The fallback is a development affordance only. The deployed profiles reject an
    unconfigured provider at startup (``Settings._validate_deploy_invariants``), so a
    deploy cannot silently end up logging reset links instead of sending them.

    :return: An EmailSender implementation.
    """
    settings = get_settings()
    if settings.email_provider == "http" and settings.email_enabled:
        return ResendEmailSender(settings)
    return ConsoleEmailSender(settings)


def _language_range_weight(parameters: str) -> float | None:
    """Read the weight of one Accept-Language range from its parameter text.

    :param parameters: Text after the ``;`` of a range, empty when there is none.
    :return: The weight, ``1.0`` when no parameter is given, or ``None`` when the
        range is not well formed: anything but a lone ``q`` parameter, or a ``q``
        that is not a number from 0 to 1.
    """
    if not parameters:
        return 1.0
    name, _, value = parameters.partition("=")
    if name.strip() != "q":
        return None
    try:
        weight = float(value.strip())
    except ValueError:
        return None
    return weight if 0.0 <= weight <= 1.0 else None


def get_email_language(
    accept_language: Annotated[str | None, Header()] = None,
) -> EmailLanguage:
    """Pick the language of an email from the ``Accept-Language`` request header.

    The header is untrusted input, so it is read defensively: only the first
    ``_LANGUAGE_HEADER_MAX_CHARS`` characters and the first
    ``_LANGUAGE_HEADER_MAX_RANGES`` ranges count. Ranges are ordered by weight, header
    order breaking ties, and the first whose primary subtag is ``cs`` or ``en`` wins.
    A range that is malformed, weighted ``0``, ``*`` or in another language is skipped.
    The value is never echoed or logged, and a bad header falls back to English rather
    than failing the request.

    :param accept_language: Raw ``Accept-Language`` header value, if any.
    :return: ``"cs"`` or ``"en"``.
    """
    if not accept_language:
        return "en"
    ranges = accept_language[:_LANGUAGE_HEADER_MAX_CHARS].split(",")[:_LANGUAGE_HEADER_MAX_RANGES]
    weighted: list[tuple[float, str]] = []
    for item in ranges:
        tag, _, parameters = item.lower().partition(";")
        weight = _language_range_weight(parameters.strip())
        if weight:
            weighted.append((weight, tag.strip().split("-")[0]))
    weighted.sort(key=lambda entry: -entry[0])
    for _, primary in weighted:
        if primary in _SUPPORTED_EMAIL_LANGUAGES:
            return _SUPPORTED_EMAIL_LANGUAGES[primary]
    return "en"


@lru_cache
def get_email_address_policy() -> EmailAddressPolicy:
    """Create the registration email-address policy, wired to its kill switches.

    Cached as a process singleton: the settings that drive it are fixed for the
    process, so the same policy (and its single ``dns.asyncresolver.Resolver``) is
    reused across requests instead of being rebuilt on every registration, which
    would re-risk a construction-time ``NoResolverConfiguration``.

    :return: An EmailAddressPolicy with both kill switches read from settings.
    """
    settings = get_settings()
    return EmailAddressPolicy(
        disposable_check_enabled=settings.disposable_email_blocking_enabled,
        mx_check_enabled=settings.mx_check_enabled,
    )


def get_turnstile_verifier() -> TurnstileVerifier:
    """Create the Turnstile verifier, disabled when the bot check is switched off.

    ``turnstile_enabled`` is the kill switch, and it lives here rather than in the
    guard: whether the check runs is a question about this deployment's configuration,
    so the routes ask the same thing either way and get an answer that always accepts
    when the check is off. That is what lets a laptop and the test suite post to the
    guarded endpoints with no widget.

    Not cached: the verifier holds nothing expensive (it opens an HTTP client per call,
    like the email sender), so a process-wide singleton would only add a cache to clear.

    :return: A TurnstileVerifier implementation.
    """
    settings = get_settings()
    if not settings.turnstile_enabled:
        return DisabledTurnstileVerifier()
    return CloudflareTurnstileVerifier(
        secret_key=settings.turnstile_secret_key,
        allowed_hostnames=frozenset(settings.turnstile_hostnames),
    )


@lru_cache(maxsize=1)
def get_storage_service() -> StorageService | None:
    """Create the storage service when bucket storage is configured.

    Cached as a process singleton: configuration is fixed for the process, so the
    underlying boto3 S3 client is built once and reused instead of being rebuilt on
    every request (the public avatar endpoint is hit frequently). The boto3 client
    is thread-safe, so sharing it across the threadpool is safe.

    Returns None when storage is not configured or initialization fails,
    which disables photo upload while leaving the rest of the API working.

    :return: A StorageService implementation, or None.
    """
    settings = get_settings()
    if not settings.storage_enabled:
        return None
    try:
        return RailwayBucketStorageService(settings)
    except StorageConfigurationError:
        return None


# --- Authorization Dependencies ---


class AccessLevel(StrEnum):
    """Access level for project authorization.

    Following DRY: single enum instead of multiple classes.
    """

    MEMBER = "member"
    ADMIN = "admin"


class RequireProjectAccess:
    """Dependency that verifies user has required access level to a project.

    Following DRY: single parameterized class replaces multiple duplicate classes.
    Following OCP: extend by adding new AccessLevel values, not new classes.

    :param access_level: Required access level (MEMBER or ADMIN)
    """

    def __init__(self, access_level: AccessLevel) -> None:
        """Initialize with required access level.

        :param access_level: Minimum access level required
        """
        self._access_level = access_level

    def __call__(
        self,
        project_id: UUID,
        current_user: CurrentUser,
        project_service: Annotated[ProjectService, Depends(get_project_service)],
        membership_service: Annotated[
            ProjectMembershipService, Depends(get_project_membership_service)
        ],
    ) -> Project:
        """Verify access level and return project.

        A non-member gets the same 404 as a missing project, so the endpoint
        never reveals that a project exists to someone with no access to it. A
        member who merely lacks the required level gets a 403, since being a
        member already tells them the project exists.

        The connection goes back to the pool before the route runs, so that a wait in
        between, such as the rate limiter's for Redis, holds none. The project therefore
        comes back detached, with its columns loaded and no relationship to read. A write
        that depends on what was checked here reads it again under the project's row lock,
        as ``lock_project_for`` does.

        :param project_id: Project UUID from path
        :param current_user: Authenticated user
        :param project_service: Project service for fetching project
        :param membership_service: Membership service for access checks
        :return: Project if user has required access
        :raises HTTPException: 404 if the project is missing or the caller is not
            a member, 403 if the caller is a member without the required level
        """
        try:
            project = project_service.get_project(project_id)
            if not project:
                # Not access_denied, which the prod alert counts: a stale link to a deleted
                # project is ordinary traffic.
                logger.info(
                    "Project not found",
                    extra={
                        "event": "project_not_found",
                        "project_id": str(project_id),
                        "user_id": str(current_user.id),
                        "required_level": self._access_level.value,
                    },
                )
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=_PROJECT_NOT_FOUND_DETAIL,
                )

            if not membership_service.is_member(project_id, current_user.id):
                self._log_denied(project_id, current_user.id, "not_member")
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=_PROJECT_NOT_FOUND_DETAIL,
                )

            if self._access_level == AccessLevel.ADMIN and not membership_service.is_admin(
                project_id, current_user.id
            ):
                self._log_denied(project_id, current_user.id, "insufficient_level")
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=_ADMIN_ONLY_DETAIL,
                )
            return project
        finally:
            project_service.release_connection()

    def _log_denied(self, project_id: UUID, user_id: UUID, reason: str) -> None:
        """Log a project access denial with structured context.

        :param project_id: Project the caller tried to access
        :param user_id: Caller's user ID
        :param reason: Why access was denied (not_member or insufficient_level)
        """
        logger.warning(
            "Project access denied",
            extra={
                "event": "access_denied",
                "project_id": str(project_id),
                "user_id": str(user_id),
                "required_level": self._access_level.value,
                "reason": reason,
            },
        )


# Pre-configured instances for common use cases
require_project_member = RequireProjectAccess(AccessLevel.MEMBER)
require_project_admin = RequireProjectAccess(AccessLevel.ADMIN)

# Type aliases for cleaner route signatures
ProjectMember = Annotated[Project, Depends(require_project_member)]
ProjectAdmin = Annotated[Project, Depends(require_project_admin)]
PreferredEmailLanguage = Annotated[EmailLanguage, Depends(get_email_language)]
