"""Centralized exception handlers for the API.

This module implements the Open/Closed Principle (OCP) by providing
a single place to handle all API exceptions. Adding new exception types
requires only adding a new entry to EXCEPTION_MAP, not modifying route handlers.
"""

import codecs
import json
import logging
import math
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile

from api.auth.logging import (
    log_current_password_locked,
    log_login_failure,
    log_password_change_failure,
)
from api.auth.revocation_store import RevocationStoreError
from api.db.error_text import first_exception
from api.exceptions import (
    AccountHasOwnedProjectsError,
    AdminCannotLeaveProjectError,
    AlreadyInvitedError,
    BeCoMeAPIError,
    CurrentPasswordIncorrectError,
    CurrentPasswordThrottledError,
    CursorWithOffsetError,
    DisposableEmailDomainError,
    EmailNotVerifiedError,
    ExampleProjectInvitationError,
    InvalidCredentialsError,
    InvalidCursorError,
    InvalidProjectDispositionError,
    InvalidResetTokenError,
    InvalidVerificationTokenError,
    InvitationNotFoundError,
    LoginThrottledError,
    MemberNotFoundError,
    NotFoundError,
    OpinionNotFoundError,
    PhotoContentMismatchError,
    PhotoDimensionsTooLargeError,
    PhotoTooLargeError,
    PhotoTypeNotAllowedError,
    PhotoUnreadableError,
    ProjectNotFoundError,
    ProjectOwnershipChangedError,
    ResetTokenExpiredError,
    ScaleExcludesOpinionsError,
    ScaleRangeError,
    TurnstileVerificationError,
    UnresolvableEmailDomainError,
    UserAlreadyMemberError,
    UserExistsError,
    UserNotFoundForInvitationError,
    ValidationError,
    ValuesOutOfRangeError,
    VerificationPasswordMismatchError,
    VerificationTokenExpiredError,
)
from api.services.email.exceptions import EmailError, EmailSendError
from api.services.storage.exceptions import (
    StorageConfigurationError,
    StorageDeleteError,
    StorageError,
    StorageUploadError,
)

logger = logging.getLogger("api.exception")

# The 403 an unverified account gets when its password was correct. Kept distinct from
# every other 403 wording so the SPA can recognize this one case and offer to resend the
# activation link instead of showing a generic "forbidden".
EMAIL_NOT_VERIFIED_DETAIL = "Email address not verified. Check your inbox for the activation link."

# The 403 an activation link gets when the password posted with it is not the one the
# link carries. Deliberately its own status and wording: the opaque 400 the token errors
# share would tell a user who mistyped that their link is dead and send them off to
# request another, and the caller already holds the link, so confirming it is live
# concedes nothing. Repeated mismatches feed the account's login lockout.
VERIFICATION_PASSWORD_MISMATCH_DETAIL = (
    "That password does not match the sign-up this link was created for."  # noqa: S105
)

# The 403 a request gets when the Turnstile bot check refuses it. One wording for every
# refusal, an absent header included, so the response tells a caller nothing about what
# the check saw or whether it is switched on at all.
TURNSTILE_REFUSED_DETAIL = "Could not confirm you are human. Reload the page and try again."

# The machine-readable half of that answer. POST /auth/login can answer 403 for two
# unrelated reasons - an unverified account and a refused bot check - and they need
# different screens. Without a code the only thing separating them in the body is the
# English sentence above, and a client matching on that breaks the moment it is reworded.
#
# The code is one value for every refusal, exactly as the wording is, so it discriminates
# for the SPA without conceding anything to a caller: it cannot say whether a token was
# presented, which part of the check failed, or whether an account exists.
TURNSTILE_REFUSED_CODE = "turnstile_refused"

# The machine-readable half of the 409 a scale change gets when an existing opinion would
# fall outside the new range. PATCH /projects/{id} has no other 409, but a client acting on
# this one (offer to widen the range, point at the opinions) should not have to match the
# English sentence to tell it apart.
SCALE_EXCLUDES_OPINIONS_CODE = "scale_excludes_opinions"

# The machine-readable half of the 400 a password change gets when the current password is
# wrong. It is a 400 and not a 401 because on an authenticated request a 401 means "no
# session": the SPA refreshes the token, retries, and signs the user out. The session here
# is fine, so the answer carries a code the form can show beside the field instead.
CURRENT_PASSWORD_INCORRECT_CODE = "current_password_incorrect"  # noqa: S105  # pragma: allowlist secret

# The machine-readable halves of the invitation refusals, so the SPA can translate them by
# code and the English sentence can be reworded without breaking a screen. One code per
# exception, and each exception has exactly one status and sentence.
INVITEE_NOT_FOUND_CODE = "invitee_not_found"
ALREADY_INVITED_CODE = "already_invited"
ALREADY_MEMBER_CODE = "already_member"
EXAMPLE_PROJECT_NOT_INVITABLE_CODE = "example_project_not_invitable"
# One code for a missing invitation and for one that belongs to someone else: they share a
# body, so a code that told them apart would reopen the question that body closes.
INVITATION_NOT_FOUND_CODE = "invitation_not_found"

# The machine-readable halves of the five 400s a profile photo upload can get, one per check
# that refuses the file, so the form can say what to change.
PHOTO_TYPE_NOT_ALLOWED_CODE = "photo_type_not_allowed"
PHOTO_TOO_LARGE_CODE = "photo_too_large"
PHOTO_CONTENT_MISMATCH_CODE = "photo_content_mismatch"
PHOTO_UNREADABLE_CODE = "photo_unreadable"
PHOTO_DIMENSIONS_TOO_LARGE_CODE = "photo_dimensions_too_large"

# The machine-readable half of the 401 a sign-in gets when the e-mail or the password is wrong.
# One value for both, as they share a detail, so the code cannot say whether the account
# exists. The SPA translates by it; the English sentence stays for any client matching on it.
INVALID_CREDENTIALS_CODE = "invalid_credentials"

# The machine-readable halves of the two 400s sign-up gets from the e-mail policy. Each depends
# on the domain string alone, never on database state, so neither says whether an account exists.
DISPOSABLE_EMAIL_DOMAIN_CODE = "disposable_email_domain"
UNRESOLVABLE_EMAIL_DOMAIN_CODE = "unresolvable_email_domain"

# The machine-readable halves of the two 422s a scale can get: an opinion value outside the
# project's scale (POST /projects/{id}/opinions), and a scale whose minimum is not below its
# maximum (PATCH /projects/{id}). Their details stay the exception messages, which carry numbers.
VALUES_OUT_OF_RANGE_CODE = "values_out_of_range"
SCALE_RANGE_INVALID_CODE = "scale_range_invalid"

# The machine-readable halves of the two refusals DELETE /users/me gives for the projects the
# caller still administers: a disposition list that does not match the owned set (409), and a
# transfer target that is not another member (422, also a demo account, which is deliberately
# indistinguishable from a non-member). The SPA shows a line of its own for each; the details
# stay the exception messages.
ACCOUNT_HAS_OWNED_PROJECTS_CODE = "account_has_owned_projects"
INVALID_PROJECT_DISPOSITION_CODE = "invalid_project_disposition"

# The machine-readable half of the 409 a project admin gets when they try to leave their own
# project (DELETE /projects/{id}/members/me). The SPA offers the ownership transfer instead.
ADMIN_CANNOT_LEAVE_CODE = "admin_cannot_leave"

# The machine-readable half of the 403 the CSRF middleware sends. That answer is built in the
# middleware, outside these handlers, so it takes the code from here and does not go through
# ERROR_CODES. One value for both refusals (header absent, header wrong), as they share a body.
# The SPA shows a "reload the page" message for it: the usual cause is a sign-in in another
# tab, after which this tab still holds the token of the old session.
CSRF_INVALID_CODE = "csrf_invalid"

# The 503 of a session store that cannot be reached.
SESSION_STORE_UNAVAILABLE_DETAIL = "Service temporarily unavailable, please try again"

# Exception to HTTP status code and message mapping
# Following OCP: extend by adding entries, not modifying handlers
# None as detail means: use exception message
EXCEPTION_MAP: dict[type[BeCoMeAPIError], tuple[int, str | None]] = {
    # 404 Not Found
    ProjectNotFoundError: (status.HTTP_404_NOT_FOUND, "Project not found"),
    MemberNotFoundError: (
        status.HTTP_404_NOT_FOUND,
        "User is not a member of this project",
    ),
    OpinionNotFoundError: (
        status.HTTP_404_NOT_FOUND,
        "You have not submitted an opinion for this project",
    ),
    InvitationNotFoundError: (status.HTTP_404_NOT_FOUND, "Invitation not found"),
    # Fixed copy on purpose: the exception message names the address that was invited, and
    # the response must not repeat it.
    UserNotFoundForInvitationError: (status.HTTP_404_NOT_FOUND, "No user found with this email"),
    # 400 Bad Request
    # Same opaque message for invalid and expired so neither can be distinguished.
    InvalidResetTokenError: (status.HTTP_400_BAD_REQUEST, "Invalid or expired reset token"),
    ResetTokenExpiredError: (status.HTTP_400_BAD_REQUEST, "Invalid or expired reset token"),
    # Same treatment for the activation link: unknown, spent, and expired are one message.
    InvalidVerificationTokenError: (
        status.HTTP_400_BAD_REQUEST,
        "Invalid or expired verification link",
    ),
    VerificationTokenExpiredError: (
        status.HTTP_400_BAD_REQUEST,
        "Invalid or expired verification link",
    ),
    # Email-policy rejections (api/services/email_policy.py). Each carries its own
    # distinguishable copy: both depend solely on the domain string, never on
    # database state, so neither can leak whether an account already exists.
    DisposableEmailDomainError: (
        status.HTTP_400_BAD_REQUEST,
        "That looks like a temporary address",
    ),
    UnresolvableEmailDomainError: (
        status.HTTP_400_BAD_REQUEST,
        "We could not find that domain. Check for a typo.",
    ),
    CurrentPasswordIncorrectError: (
        status.HTTP_400_BAD_REQUEST,
        "Current password is incorrect",
    ),
    # Profile-photo upload refusals (POST /users/me/photo).
    PhotoTypeNotAllowedError: (
        status.HTTP_400_BAD_REQUEST,
        "Invalid file type. Allowed: JPEG, PNG, GIF, WebP",
    ),
    PhotoTooLargeError: (status.HTTP_400_BAD_REQUEST, "File too large. Maximum size is 5 MB"),
    PhotoContentMismatchError: (
        status.HTTP_400_BAD_REQUEST,
        "File content does not match declared type",
    ),
    PhotoUnreadableError: (
        status.HTTP_400_BAD_REQUEST,
        "The image could not be read. Try saving it again as JPEG or PNG.",
    ),
    PhotoDimensionsTooLargeError: (
        status.HTTP_400_BAD_REQUEST,
        "Image dimensions are too large. Maximum is 8192 pixels per side "
        "and about 16.8 megapixels in total",
    ),
    # 401 Unauthorized
    InvalidCredentialsError: (
        status.HTTP_401_UNAUTHORIZED,
        "Incorrect email or password",
    ),
    # 403 Forbidden
    EmailNotVerifiedError: (status.HTTP_403_FORBIDDEN, EMAIL_NOT_VERIFIED_DETAIL),
    VerificationPasswordMismatchError: (
        status.HTTP_403_FORBIDDEN,
        VERIFICATION_PASSWORD_MISMATCH_DETAIL,
    ),
    TurnstileVerificationError: (status.HTTP_403_FORBIDDEN, TURNSTILE_REFUSED_DETAIL),
    # 429 Too Many Requests
    LoginThrottledError: (
        status.HTTP_429_TOO_MANY_REQUESTS,
        "Too many failed login attempts. Please try again later.",
    ),
    CurrentPasswordThrottledError: (
        status.HTTP_429_TOO_MANY_REQUESTS,
        "Too many failed password attempts. Please try again later.",
    ),
    # 409 Conflict
    AccountHasOwnedProjectsError: (
        status.HTTP_409_CONFLICT,
        "Cannot delete your account while you are the admin of one or more projects. "
        "Transfer ownership or delete those projects first.",
    ),
    AdminCannotLeaveProjectError: (
        status.HTTP_409_CONFLICT,
        "The project admin cannot leave the project. Transfer ownership to another member first.",
    ),
    ScaleExcludesOpinionsError: (
        status.HTTP_409_CONFLICT,
        "Existing opinions fall outside the new scale. "
        "Widen the range, or ask the experts to change their opinions first.",
    ),
    # A transfer committed between the access check and this write, so the caller is no longer
    # the admin they were authorized as. Reloading the project shows the new one.
    ProjectOwnershipChangedError: (
        status.HTTP_409_CONFLICT,
        "The project owner changed while this request was being processed. "
        "Reload the project and try again.",
    ),
    UserExistsError: (status.HTTP_409_CONFLICT, "Email already registered"),
    UserAlreadyMemberError: (
        status.HTTP_409_CONFLICT,
        "You are already a member of this project",
    ),
    AlreadyInvitedError: (status.HTTP_409_CONFLICT, "User already has a pending invitation"),
    # The invite route catches this to log the rejection and re-raises it, so the invite and
    # accept routes answer through this one entry.
    ExampleProjectInvitationError: (
        status.HTTP_409_CONFLICT,
        "The example project cannot take invitations",
    ),
    # 422 Unprocessable Content
    ValuesOutOfRangeError: (status.HTTP_422_UNPROCESSABLE_CONTENT, None),  # Use exception message
    ScaleRangeError: (status.HTTP_422_UNPROCESSABLE_CONTENT, None),  # Use exception message
    InvalidCursorError: (status.HTTP_422_UNPROCESSABLE_CONTENT, "The cursor cannot be read"),
    CursorWithOffsetError: (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "A cursor cannot be combined with an offset",
    ),
    # 503 Service Unavailable, for storage faults.
    # No storage exception's text may reach the caller, whichever service raised it: the
    # error behind one can name the bucket host and object key. The lookup below matches
    # types exactly, so every subclass needs its own entry: without one it falls through
    # to BeCoMeAPIError and returns str(exc). The photo endpoint is public, so that text
    # would be world-readable.
    StorageError: (status.HTTP_503_SERVICE_UNAVAILABLE, "Storage temporarily unavailable"),
    StorageConfigurationError: (status.HTTP_503_SERVICE_UNAVAILABLE, "Storage is not available"),
    StorageUploadError: (status.HTTP_503_SERVICE_UNAVAILABLE, "Failed to upload photo"),
    StorageDeleteError: (status.HTTP_503_SERVICE_UNAVAILABLE, "Failed to delete photo"),
    # The same holds for the mail provider: its error names the API URL.
    EmailError: (status.HTTP_503_SERVICE_UNAVAILABLE, "Email temporarily unavailable"),
    EmailSendError: (status.HTTP_503_SERVICE_UNAVAILABLE, "Email temporarily unavailable"),
}

# Stable codes for the answers a client has to branch on, sent as a "code" field beside
# "detail". Only exceptions that need one appear here: everything else keeps a body of
# exactly {"detail": ...}, so adding a code to one error changes no other response.
#
# Looked up by exact type, as EXCEPTION_MAP is. A subclass added later without an entry
# here also misses EXCEPTION_MAP, so it answers 400 rather than a 403 the SPA could
# mistake for one of these - the omission is loud rather than silent.
ERROR_CODES: dict[type[BeCoMeAPIError], str] = {
    TurnstileVerificationError: TURNSTILE_REFUSED_CODE,
    ScaleExcludesOpinionsError: SCALE_EXCLUDES_OPINIONS_CODE,
    CurrentPasswordIncorrectError: CURRENT_PASSWORD_INCORRECT_CODE,
    UserNotFoundForInvitationError: INVITEE_NOT_FOUND_CODE,
    AlreadyInvitedError: ALREADY_INVITED_CODE,
    UserAlreadyMemberError: ALREADY_MEMBER_CODE,
    ExampleProjectInvitationError: EXAMPLE_PROJECT_NOT_INVITABLE_CODE,
    InvitationNotFoundError: INVITATION_NOT_FOUND_CODE,
    PhotoTypeNotAllowedError: PHOTO_TYPE_NOT_ALLOWED_CODE,
    PhotoTooLargeError: PHOTO_TOO_LARGE_CODE,
    PhotoContentMismatchError: PHOTO_CONTENT_MISMATCH_CODE,
    PhotoUnreadableError: PHOTO_UNREADABLE_CODE,
    PhotoDimensionsTooLargeError: PHOTO_DIMENSIONS_TOO_LARGE_CODE,
    InvalidCredentialsError: INVALID_CREDENTIALS_CODE,
    DisposableEmailDomainError: DISPOSABLE_EMAIL_DOMAIN_CODE,
    UnresolvableEmailDomainError: UNRESOLVABLE_EMAIL_DOMAIN_CODE,
    ValuesOutOfRangeError: VALUES_OUT_OF_RANGE_CODE,
    ScaleRangeError: SCALE_RANGE_INVALID_CODE,
    AccountHasOwnedProjectsError: ACCOUNT_HAS_OWNED_PROJECTS_CODE,
    InvalidProjectDispositionError: INVALID_PROJECT_DISPOSITION_CODE,
    AdminCannotLeaveProjectError: ADMIN_CANNOT_LEAVE_CODE,
}

# Default mappings for base exception classes
DEFAULT_STATUS_CODES: dict[type[BeCoMeAPIError], int] = {
    NotFoundError: status.HTTP_404_NOT_FOUND,
    ValidationError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    BeCoMeAPIError: status.HTTP_400_BAD_REQUEST,
}


def status_and_fixed_detail(exception: type[BeCoMeAPIError]) -> tuple[int, str | None]:
    """Look up how an exception class is answered.

    :param exception: The exception class.
    :return: Tuple of (status_code, fixed_detail). The detail is None where the answer
        carries the exception's own message.
    """
    # Check exact match first
    if exception in EXCEPTION_MAP:
        return EXCEPTION_MAP[exception]

    # Fall back to base class mapping
    status_code = next(
        code for base, code in DEFAULT_STATUS_CODES.items() if issubclass(exception, base)
    )
    return status_code, None


def _get_status_and_detail(exc: BeCoMeAPIError) -> tuple[int, str]:
    """Get HTTP status code and detail message for an exception.

    :param exc: The exception instance
    :return: Tuple of (status_code, detail_message)
    """
    status_code, fixed_detail = status_and_fixed_detail(type(exc))
    return status_code, fixed_detail or str(exc)


def become_api_error_handler(request: Request, exc: BeCoMeAPIError) -> JSONResponse:
    """Handle all BeCoMeAPIError exceptions.

    :param request: FastAPI request
    :param exc: The exception instance
    :return: JSON response with the error detail, plus a ``code`` for the exceptions
        that carry one (see ``ERROR_CODES``)
    """
    status_code, detail = _get_status_and_detail(exc)

    # Server faults are logged as errors, client faults as warnings.
    level = (
        logging.ERROR if status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR else logging.WARNING
    )
    logger.log(
        level,
        "%s -> %d",
        type(exc).__name__,
        status_code,
        extra={
            "event": "api_error_response",
            "request_id": getattr(request.state, "request_id", None),
            "status_code": status_code,
            "path": request.url.path,
            "exception_type": type(exc).__name__,
        },
    )

    # Special handling for auth errors
    headers = None
    if isinstance(exc, InvalidCredentialsError):
        headers = {"WWW-Authenticate": "Bearer"}
        if exc.email:
            log_login_failure(exc.email, exc.reason, request)
    elif isinstance(exc, CurrentPasswordIncorrectError):
        # A wrong current password is a distinct security event from a failed
        # login, so it does not pollute brute-force alerting on login_failure.
        log_password_change_failure(request)
    elif isinstance(exc, CurrentPasswordThrottledError):
        log_current_password_locked(request)

    content: dict[str, str] = {"detail": detail}
    code = ERROR_CODES.get(type(exc))
    if code is not None:
        content["code"] = code

    return JSONResponse(
        status_code=status_code,
        content=content,
        headers=headers,
    )


def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle any exception not covered by a more specific handler.

    Logs the traceback at ERROR level, with the exceptions reduced as ``SafeTextFormatter`` in
    ``api/observability/logging_config.py`` reduces them, and returns an opaque 500 so internal
    details never leak to the client. The record names the type of the exception and the type of the
    first exception its traceback prints (``root_cause_type``), which differ when the exception was
    raised from or while handling another.

    :param request: FastAPI request
    :param exc: The unhandled exception
    :return: Generic 500 JSON response
    """
    logger.error(
        "Unhandled exception",
        exc_info=exc,
        extra={
            "event": "unhandled_exception",
            "request_id": getattr(request.state, "request_id", None),
            "path": request.url.path,
            "exception_type": type(exc).__name__,
            "root_cause_type": type(first_exception(exc)).__name__,
        },
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error"},
    )


def revocation_store_unavailable_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return 503 when the revocation/session store (Redis) is unreachable.

    The store is fail-closed, so a Redis fault raises ``RevocationStoreError``. Token
    validation already converts that to a 401, but the session-write calls in login,
    refresh, and logout would otherwise surface a raw 500; this maps them to a clean 503.

    :param request: FastAPI request.
    :param exc: The raised ``RevocationStoreError``.
    :return: A 503 JSON response.
    """
    logger.error(
        "Revocation store unavailable",
        exc_info=exc,
        extra={
            "event": "revocation_store_request_failed",
            "request_id": getattr(request.state, "request_id", None),
            "path": request.url.path,
            "exception_type": type(exc).__name__,
        },
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": SESSION_STORE_UNAVAILABLE_DETAIL},
    )


def _finite_or_str(value: float) -> float | str:
    """Return a finite float unchanged and the string form of ``nan``, ``inf`` or ``-inf``."""
    return value if math.isfinite(value) else str(value)


# The start of a value tells what was sent, and escapes make an answer longer than its body.
_QUOTED_LENGTH = 1024

# One body can hold more refused values than anybody reads, one error for each. The length is
# counted with other scripts as escapes, so an answer in them ends sooner.
_MAX_DETAIL_LENGTH = 64 * 1024


def _printable(value: str) -> str:
    """Return the text with every lone surrogate written out as its escape, such as ``\\ud800``."""
    return value.encode("utf-8", "backslashreplace").decode("utf-8")


def _quoted(value: str) -> str:
    """Return printable text, of more than ``_QUOTED_LENGTH`` characters the start and the size."""
    if len(value) <= _QUOTED_LENGTH:
        return _printable(value)
    return f"{_printable(value[:_QUOTED_LENGTH])}... ({len(value)} characters)"


def _bytes_as_text(value: bytes) -> str:
    """Return the bytes as UTF-8 text, with those that are no text as escapes, such as ``\\xff``.

    Of more than ``_QUOTED_LENGTH`` only the start is quoted, up to the last whole character,
    followed by the size of all of them.
    """
    if len(value) <= _QUOTED_LENGTH:
        return value.decode("utf-8", "backslashreplace")
    # Not final, so a character that the cut divides is left out and not taken for no text.
    decoder = codecs.getincrementaldecoder("utf-8")("backslashreplace")
    return f"{decoder.decode(value[:_QUOTED_LENGTH])}... ({len(value)} bytes)"


def _upload_name(value: UploadFile) -> str:
    """Return the file name of an upload as quoted text, or ``""`` when it has none."""
    return _quoted(value.filename or "")


def _is_long_container(value: object) -> bool:
    """Return whether an object or a list holds more than ``_QUOTED_LENGTH`` characters.

    The count stops at the limit, so a large value costs no more than a small one.
    """
    if not isinstance(value, dict | list):
        return False
    room = _QUOTED_LENGTH
    parts: list[object] = [value]
    while parts and room >= 0:
        part = parts.pop()
        if isinstance(part, dict | list):
            # At least one character for each entry, so a longer one is not even opened.
            room -= len(part) + 2
            if room >= 0:
                parts.extend(part)
                if isinstance(part, dict):
                    parts.extend(part.values())
        else:
            room -= len(str(part))
    return room < 0


def _encoded_errors(errors: Sequence[Any]) -> list[Any]:
    """Return the validation errors as JSON values that take ``_MAX_DETAIL_LENGTH`` at most.

    :param errors: Errors of Pydantic, each a dict with ``type``, ``loc``, ``msg`` and ``input``
    :return: The errors in their order, without the ones past the limit; always the first one
    """
    detail: list[Any] = []
    room = _MAX_DETAIL_LENGTH
    for error in errors:
        if _is_long_container(error.get("input")):
            error = {key: part for key, part in error.items() if key != "input"}
        encoded = jsonable_encoder(
            error,
            custom_encoder={
                float: _finite_or_str,
                str: _quoted,
                bytes: _bytes_as_text,
                UploadFile: _upload_name,
            },
        )
        room -= len(json.dumps(encoded))
        if detail and room < 0:
            break
        detail.append(encoded)
    return detail


def request_validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Return 422 for a failed request validation, in FastAPI's default body shape.

    Pydantic echoes the rejected input back in the error, and ``JSONResponse`` cannot render
    three things a body may hold: a non-finite float; a lone surrogate, half of a UTF-16 pair,
    which UTF-8 has no bytes for; and bytes that are no UTF-8, in a body not sent as JSON. Each
    goes into the answer as readable text, and an uploaded file as its file name alone.

    The answer stays short whatever was sent: a long text, or a long body not sent as JSON, is
    quoted by its start, a long object or list is left out, and the list of errors ends at
    ``_MAX_DETAIL_LENGTH``.

    :param request: FastAPI request
    :param exc: The request validation error
    :return: 422 JSON response with ``{"detail": [...]}``, non-finite inputs as strings, lone
        surrogates and undecodable bytes as escapes, uploads as file names
    """
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": _encoded_errors(exc.errors())},
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register all exception handlers with the FastAPI app.

    Call this in create_app() to enable centralized error handling.

    :param app: FastAPI application instance
    """
    app.add_exception_handler(BeCoMeAPIError, become_api_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, request_validation_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RevocationStoreError, revocation_store_unavailable_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
