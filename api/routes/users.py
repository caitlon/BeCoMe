"""User management routes: profile, password, photo, account deletion."""

import logging
from contextlib import suppress
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from fastapi.concurrency import run_in_threadpool

from api.auth.jwt import ending_earlier_sessions
from api.auth.logging import log_account_deletion, log_data_export, log_password_change
from api.auth.login_throttle import LoginThrottle, get_current_password_throttle
from api.auth.revocation_store import RevocationStore, get_revocation_store
from api.current_user import (
    INVALID_CREDENTIALS_DETAIL,
    SIGNED_IN,
    CurrentUser,
    CurrentUserFresh,
    unauthorized,
)
from api.db.models import User
from api.dependencies import (
    get_calculation_service,
    get_data_export_service,
    get_project_membership_service,
    get_project_service,
    get_storage_service,
    get_user_service,
)
from api.exceptions import (
    AccountHasOwnedProjectsError,
    CurrentPasswordIncorrectError,
    CurrentPasswordThrottledError,
    InvalidProjectDispositionError,
    MemberNotFoundError,
    PhotoContentMismatchError,
    PhotoDimensionsTooLargeError,
    PhotoTooLargeError,
    PhotoTypeNotAllowedError,
    PhotoUnreadableError,
    ProjectNotFoundError,
    ProjectOwnershipChangedError,
)
from api.middleware.rate_limit import (
    LIMIT_PHOTO,
    LIMIT_PWD_RESET,
    LIMIT_STANDARD,
    LIMIT_UPLOAD,
    limiter,
)
from api.openapi_responses import (
    CSRF_REFUSED,
    RATE_LIMITED,
    STORE_UNAVAILABLE,
    UNREADABLE_BODY,
    Refusal,
    binary_content,
    refusals,
)
from api.routes.releasing_route import ReleasingRoute
from api.schemas.auth import (
    ChangePasswordRequest,
    DeleteAccountRequest,
    UpdateUserRequest,
    UserResponse,
)
from api.schemas.data_export import DataExportResponse
from api.services.calculation_service import CalculationService
from api.services.data_export_service import DataExportService
from api.services.project_membership_service import ProjectMembershipService
from api.services.project_service import ProjectService
from api.services.storage import validation
from api.services.storage.base import StorageService
from api.services.storage.exceptions import (
    StorageDeleteError,
    StorageError,
    StorageUploadError,
)
from api.services.storage.normalisation import UnreadableImageError, normalise_image
from api.services.user_service import PhotoKeyUnconfirmedError, UserService
from api.utils.photo_links import photo_version
from api.utils.streaming import StoredObjectResponse
from api.utils.upload import UploadTooLarge, read_within_limit

# Password change, account deletion, and the GDPR export are logged by
# api/auth/logging.py; the storage layer logs its own s3_* events and the dimension
# rejection. What is left for this router is the profile write and the photo refusals,
# which it logs itself before raising, since the exception handler records only the type.
logger = logging.getLogger("api.route.users")

router = APIRouter(
    prefix="/api/v1/users",
    tags=["users"],
    responses=refusals(RATE_LIMITED),
    route_class=ReleasingRoute,
)

_PHOTO_NOT_FOUND = "Photo not found"
_PHOTO_UPLOAD_UNAVAILABLE = "Photo upload is not available"

# Both routes that confirm the current password can answer these.
_PASSWORD_CONFIRMATION = (
    *SIGNED_IN,
    CSRF_REFUSED,
    CurrentPasswordIncorrectError,
    CurrentPasswordThrottledError,
    RATE_LIMITED,
    STORE_UNAVAILABLE,
    UNREADABLE_BODY,
)

# A stored photo keeps the type it was uploaded with.
_PHOTO_CONTENT = binary_content(sorted(validation.ALLOWED_CONTENT_TYPES))


def _verify_current_password(
    service: UserService, user: User, current_password: str, throttle: LoginThrottle
) -> None:
    """Check the current password, counting a miss against the account.

    Both routes that confirm the current password go through here, so their misses add up
    on one counter. A slot on it is reserved before the password is checked, as
    ``POST /login`` reserves its own: a locked account is refused even with the right
    password and nothing else runs, and parallel requests cannot pass more checks than the
    budget allows.

    :param service: User service (owns the comparison)
    :param user: The signed-in user
    :param current_password: Password to compare against the stored hash
    :param throttle: Per-account current-password throttle
    :raises CurrentPasswordThrottledError: If the account is locked
    :raises CurrentPasswordIncorrectError: If the password does not match
    """
    key = str(user.id)
    if not throttle.reserve(key):
        raise CurrentPasswordThrottledError
    try:
        service.verify_current_password(user, current_password)
    except CurrentPasswordIncorrectError:
        throttle.confirm_failure(key)
        raise
    except Exception:
        # An error is not a failed guess, so it must not spend the budget.
        throttle.release(key)
        raise
    throttle.reset(key)


def _photo_upload_rejected(reason: str, user_id: UUID, **fields: object) -> None:
    """Record a refused photo upload.

    :param reason: Which check refused it, e.g. ``content_type``.
    :param user_id: Uploader.
    :param fields: Extra context, never the file's bytes.
    """
    logger.warning(
        "Photo upload rejected",
        extra={
            "event": "photo_upload_rejected",
            "reason": reason,
            "user_id": str(user_id),
            **fields,
        },
    )


def _photo_not_found(reason: str, user_id: UUID) -> None:
    """Record a 404 from the public photo proxy.

    DEBUG rather than WARNING: the endpoint is public and fires on every avatar render,
    so a missing photo is ordinary traffic rather than a signal.

    :param reason: Which branch answered 404.
    :param user_id: User whose photo was requested.
    """
    logger.debug(
        _PHOTO_NOT_FOUND,
        extra={"event": "photo_not_found", "reason": reason, "user_id": str(user_id)},
    )


# Profile photo URLs are versioned: build_photo_url appends ?v=<token> taken from the
# stored object key, and every upload mints a fresh key. A versioned URL therefore always
# resolves to the same bytes and can be cached for as long as a cache will hold it.
_VERSIONED_PHOTO_CACHE_CONTROL = "public, max-age=31536000, immutable"

# The bare path carries no version, so its bytes change when the photo does. Nothing the
# API emits looks like that, but a hand-written or truncated URL would, and pinning it for
# a year in a shared cache would serve one person's old avatar to everyone who asked.
_UNVERSIONED_PHOTO_CACHE_CONTROL = "public, max-age=300"


def _discard_photo(storage_service: StorageService | None, photo_key: str | None) -> None:
    """Delete a stored photo, best effort: the storage layer logs a failure.

    :param storage_service: Storage service, None when not configured.
    :param photo_key: Object key, None when there is nothing to delete.
    """
    if storage_service and photo_key:
        with suppress(StorageDeleteError):
            storage_service.delete(photo_key)


def _discard_account_files(storage_service: StorageService | None, user_id: UUID) -> None:
    """Delete everything stored under an account, best effort: the storage layer logs a failure.

    :param storage_service: Storage service, None when not configured.
    :param user_id: Owner of the files.
    """
    if storage_service:
        with suppress(StorageError):
            storage_service.delete_account(user_id)


def _check_and_store_photo(
    content: bytes,
    content_type: str,
    user: User,
    user_service: UserService,
    storage_service: StorageService,
) -> UserResponse:
    """Check the bytes of an upload, store the photo and record its key on the account.

    The stored file is the normalised one, see :func:`normalise_image`. The old photo is deleted
    only once the account points at the new one, so a failed upload leaves the old photo in
    place. If recording the key fails, the new object is deleted, unless the database cannot say
    which key the account holds.

    It runs in a worker thread because the Pillow work, the bucket calls and the commit all
    block, and on the event loop the worker would answer nothing else meanwhile.

    :param content: The uploaded bytes, already within the size cap.
    :param content_type: Declared type, already one of the allowed ones.
    :param user: Uploader.
    :param user_service: User service (writes the object key).
    :param storage_service: Storage service.
    :return: Updated user profile.
    :raises PhotoContentMismatchError: If the bytes do not match the declared type.
    :raises PhotoUnreadableError: If the image header or the file structure cannot be read.
    :raises PhotoDimensionsTooLargeError: If the canvas is over the pixel budget.
    :raises StorageUploadError: If the storage does not take the file.
    :raises PhotoKeyUnconfirmedError: If the database cannot say whether the key was recorded.
    :raises HTTPException: 401 if the account was deleted while the upload ran.
    """
    # Validate actual file content matches claimed type (magic bytes check)
    if not validation.validate_image_content(content, content_type):
        _photo_upload_rejected("content_mismatch", user.id, content_type=content_type)
        raise PhotoContentMismatchError("File content does not match declared type")

    # A file can carry the right signature and still be corrupt. Telling that apart from an
    # oversized canvas keeps the dimensions refusal from naming the wrong cause.
    if not validation.validate_image_readable(content):
        _photo_upload_rejected("unreadable", user.id, content_type=content_type)
        raise PhotoUnreadableError("Image header could not be parsed")

    # The byte cap says nothing about the pixel canvas: a small, highly compressible
    # file can declare a gigapixel image whose decode would exhaust memory.
    if not validation.validate_image_dimensions(content):
        raise PhotoDimensionsTooLargeError("Image dimensions exceed the limit")

    try:
        content = normalise_image(content, content_type)
    except UnreadableImageError as error:
        _photo_upload_rejected(
            "unreadable",
            user.id,
            content_type=content_type,
            error_type=type(error.__cause__ or error).__name__,
        )
        raise PhotoUnreadableError("Image file could not be read") from None

    # Read while ``user`` is whole: a rollback in the write below expires it.
    user_id = user.id

    # Upload the new photo and store its object key
    photo_key = storage_service.upload(content, content_type, str(user_id))

    try:
        replaced = user_service.replace_photo_key(user_id, photo_key)
    except PhotoKeyUnconfirmedError:
        # The row may hold either key, so neither object is deleted.
        raise
    except Exception:
        user_service.release_connection()
        _discard_photo(storage_service, photo_key)
        raise
    if replaced is None:
        # The account was deleted while the storage was answering, so the object has no owner.
        _discard_photo(storage_service, photo_key)
        logger.warning(
            "Photo upload dropped",
            extra={"event": "photo_upload_account_gone", "user_id": str(user_id)},
        )
        raise unauthorized(INVALID_CREDENTIALS_DETAIL)
    _discard_photo(storage_service, replaced.previous_key)
    logger.info(
        "Profile photo uploaded",
        extra={
            "event": "photo_uploaded",
            "user_id": str(user_id),
            "size_bytes": len(content),
            "content_type": content_type,
        },
    )
    return UserResponse.from_user(replaced.user)


@router.get("/me", summary="Get current user profile", responses=refusals(*SIGNED_IN))
def get_current_user_profile(current_user: CurrentUser) -> UserResponse:
    """Return the authenticated user's profile.

    :param current_user: User from JWT token
    :return: User profile data
    """
    return UserResponse.from_user(current_user)


@router.get(
    "/me/export",
    summary="Export current user's personal data (GDPR Article 20)",
    responses=refusals(*SIGNED_IN),
)
@limiter.limit(LIMIT_STANDARD)
def export_current_user_data(
    request: Request,
    current_user: CurrentUserFresh,
    service: Annotated[DataExportService, Depends(get_data_export_service)],
) -> DataExportResponse:
    """Return all of the authenticated user's data in machine-readable form.

    Serves the GDPR Article 20 right to data portability: profile, owned
    projects with results, memberships, submitted opinions, and pending
    invitations. Password material is never included.

    :param request: FastAPI request (for rate limiting and audit logging)
    :param current_user: User from JWT token
    :param service: Data export service
    :return: The user's full data export
    """
    export = service.build_export(current_user)
    log_data_export(current_user.id, request)
    return export


@router.put(
    "/me",
    summary="Update current user profile",
    responses=refusals(*SIGNED_IN, CSRF_REFUSED, UNREADABLE_BODY),
)
def update_current_user(
    current_user: CurrentUserFresh,
    request: UpdateUserRequest,
    service: Annotated[UserService, Depends(get_user_service)],
) -> UserResponse:
    """Update the authenticated user's profile.

    :param current_user: User from JWT token
    :param request: Fields to update
    :param service: User service
    :return: Updated user profile
    """
    updated = service.update_user(
        user=current_user,
        first_name=request.first_name,
        last_name=request.last_name,
        assistant_objection=request.assistant_objection,
    )
    # Field names only. The values are the user's own name, which the record does not
    # need to say that the profile changed.
    logger.info(
        "Profile updated",
        extra={
            "event": "profile_updated",
            "user_id": str(current_user.id),
            "fields": [
                name
                for name, value in (
                    ("first_name", request.first_name),
                    ("last_name", request.last_name),
                    ("assistant_objection", request.assistant_objection),
                )
                if value is not None
            ],
        },
    )
    return UserResponse.from_user(updated)


@router.put(
    "/me/password",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Change current user password",
    responses=refusals(*_PASSWORD_CONFIRMATION),
)
@limiter.limit(LIMIT_PWD_RESET)
def change_password(
    request: Request,
    current_user: CurrentUserFresh,
    data: ChangePasswordRequest,
    service: Annotated[UserService, Depends(get_user_service)],
    store: Annotated[RevocationStore, Depends(get_revocation_store)],
    throttle: Annotated[LoginThrottle, Depends(get_current_password_throttle)],
) -> None:
    """Change the authenticated user's password.

    CurrentPasswordIncorrectError is handled by centralized exception middleware, which
    answers 400 with the code ``current_password_incorrect``. Rate limited to prevent
    password guessing attacks, and wrong current passwords are also counted per account,
    together with those of the account deletion, with a lock once the threshold is passed
    (``CurrentPasswordThrottledError``, 429). Every token issued before the change is
    invalidated (M1).

    :param request: FastAPI request (for rate limiting)
    :param current_user: User from JWT token
    :param data: Current and new password
    :param service: User service
    :param store: Revocation store (invalidates sessions issued before the change)
    :param throttle: Per-account current-password throttle
    :raises CurrentPasswordThrottledError: If the account is locked after repeated misses
    """
    # Order matters: verify, then close the session window, then write. Revoking before
    # the write means a store fault surfaces as a 503 with the password unchanged, rather
    # than committing the new password while old sessions stay valid. Verifying first
    # keeps a mistyped current password from logging the user out everywhere.
    _verify_current_password(service, current_user, data.current_password, throttle)
    with ending_earlier_sessions(current_user.id, store):
        service.set_password(current_user, data.new_password)

    log_password_change(current_user.id, request)


@router.delete(
    "/me",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete current user account",
    responses=refusals(
        *_PASSWORD_CONFIRMATION,
        AccountHasOwnedProjectsError,
        InvalidProjectDispositionError,
        ProjectNotFoundError,
        MemberNotFoundError,
        ProjectOwnershipChangedError,
    ),
)
@limiter.limit(LIMIT_PWD_RESET)
def delete_current_user(
    request: Request,
    current_user: CurrentUserFresh,
    data: DeleteAccountRequest,
    service: Annotated[UserService, Depends(get_user_service)],
    project_service: Annotated[ProjectService, Depends(get_project_service)],
    membership_service: Annotated[
        ProjectMembershipService, Depends(get_project_membership_service)
    ],
    storage_service: Annotated[StorageService | None, Depends(get_storage_service)],
    store: Annotated[RevocationStore, Depends(get_revocation_store)],
    calculation_service: Annotated[CalculationService, Depends(get_calculation_service)],
    throttle: Annotated[LoginThrottle, Depends(get_current_password_throttle)],
) -> None:
    """Delete the authenticated user's account (GDPR Article 17, right to erasure).

    The current password is checked first, before any project is read or any disposition
    validated, so a wrong password is refused with nothing touched. This is the same check
    as a password change: CurrentPasswordIncorrectError is handled by centralized exception
    middleware, which answers 400 with the code ``current_password_incorrect``. The rate
    limit has the same value as the password change, and the misses of the two routes are
    counted together per account: a locked account is refused with 429 before anything else
    runs.

    Every project the user still admins must be handled first via ``data``: transfer it
    to another member, or delete it (its opinions and invitations cascade away). This
    keeps erasure from silently destroying other experts' contributions while still
    letting the user leave. Everything stored under the account in object storage is removed
    too, best effort: a storage failure does not stop the deletion.
    Every token issued for this account is invalidated (M2), so a still-warm cache
    entry cannot serve the deleted account past this request. Results of projects that lose
    an opinion are recalculated in the same transaction as the account deletion.

    :param request: FastAPI request (for logging)
    :param current_user: User from JWT token
    :param service: User service
    :param project_service: Project service (ownership handling)
    :param membership_service: Membership service (validates transfer targets)
    :param storage_service: Storage service (None when not configured)
    :param store: Revocation store (invalidates tokens issued before the deletion)
    :param calculation_service: Calculation service (recalculates affected project results)
    :param throttle: Per-account current-password throttle
    :param data: Current password and per-owned-project dispositions (transfer or delete)
    :raises CurrentPasswordIncorrectError: If the current password does not match
    :raises CurrentPasswordThrottledError: If the account is locked after repeated misses
    :raises AccountHasOwnedProjectsError: If an owned project has no disposition
    :raises InvalidProjectDispositionError: If a transfer target is not another member
    """
    _verify_current_password(service, current_user, data.current_password, throttle)

    user_id = current_user.id
    dispositions = data.project_dispositions
    owned_ids = {p.id for p in project_service.get_owned_projects(user_id)}

    # Each owned project must be handled exactly once; no disposition may name a project
    # the user does not own.
    if {d.project_id for d in dispositions} != owned_ids or len(dispositions) != len(owned_ids):
        raise AccountHasOwnedProjectsError(
            "Provide a disposition (transfer or delete) for each project you own."
        )

    # Validate everything before mutating anything, so a bad disposition cannot leave the
    # account half-erased.
    transfers: list[tuple[UUID, UUID]] = []
    deletes: list[UUID] = []
    for d in dispositions:
        if d.action == "delete":
            deletes.append(d.project_id)
        elif d.new_admin_id is None or d.new_admin_id == user_id:
            raise InvalidProjectDispositionError(
                "A transfer must name another member as the new admin."
            )
        elif not membership_service.is_member(
            d.project_id, d.new_admin_id
        ) or membership_service.is_demo_account(d.new_admin_id):
            # A demo account passes is_member (it is seeded into every example project),
            # so it needs its own check here rather than being caught by the branch
            # above. It is treated the same as a non-member, for the same reason
            # ProjectService.transfer_ownership refuses one.
            raise InvalidProjectDispositionError("The new admin must be a member of the project.")
        else:
            transfers.append((d.project_id, d.new_admin_id))

    for project_id, new_admin_id in transfers:
        project_service.transfer_ownership(project_id, new_admin_id, admin_id=user_id)
    for project_id in deletes:
        project_service.delete_project(project_id, admin_id=user_id)

    email = current_user.email
    # The bucket is asked next, so the connection goes back to the pool first.
    service.release_connection()

    # Erasure covers object storage too (GDPR Art. 17), whatever the row points at.
    _discard_account_files(storage_service, user_id)

    last_key = service.delete_user(current_user, calculation_service)
    # By its key as well: an upload that committed while this request ran may not be in the
    # listing, and the photo goes even when the listing failed.
    _discard_photo(storage_service, last_key)

    # M2: revoke the deleted user's tokens so the account cannot outlive its data
    # via a still-warm cache entry (decode rejects the token before the cache).
    store.set_user_valid_after(user_id, datetime.now(UTC))

    log_account_deletion(user_id, email, request)


@router.post(
    "/me/photo",
    summary="Upload profile photo",
    responses=refusals(
        *SIGNED_IN,
        CSRF_REFUSED,
        PhotoTypeNotAllowedError,
        PhotoTooLargeError,
        PhotoContentMismatchError,
        PhotoUnreadableError,
        PhotoDimensionsTooLargeError,
        UNREADABLE_BODY,
        StorageUploadError,
        Refusal(503, _PHOTO_UPLOAD_UNAVAILABLE),
    ),
)
@limiter.limit(LIMIT_UPLOAD)
async def upload_photo(
    request: Request,
    current_user: CurrentUserFresh,
    file: Annotated[UploadFile, File(description="Profile photo (JPEG, PNG, GIF, WebP, max 5MB)")],
    user_service: Annotated[UserService, Depends(get_user_service)],
    storage_service: Annotated[StorageService | None, Depends(get_storage_service)],
) -> UserResponse:
    """Upload or replace user profile photo.

    Rate limited to prevent storage abuse.

    :param request: FastAPI request (for rate limiting)
    :param current_user: Authenticated user
    :param file: Uploaded image file
    :param user_service: User service
    :param storage_service: Storage service (None if not configured)
    :return: Updated user profile
    """
    if storage_service is None:
        _photo_upload_rejected("storage_unavailable", current_user.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_PHOTO_UPLOAD_UNAVAILABLE,
        )

    # Validate content type
    content_type = file.content_type
    if content_type is None or content_type not in validation.ALLOWED_CONTENT_TYPES:
        _photo_upload_rejected("content_type", current_user.id, content_type=content_type)
        raise PhotoTypeNotAllowedError(f"Content type {content_type} is not allowed")

    # Read the upload in bounded chunks so an over-large file never fully buffers.
    try:
        content = await read_within_limit(file, validation.MAX_FILE_SIZE_BYTES)
    except UploadTooLarge:
        _photo_upload_rejected(
            "too_large", current_user.id, limit_bytes=validation.MAX_FILE_SIZE_BYTES
        )
        raise PhotoTooLargeError("File exceeds the size limit") from None

    return await run_in_threadpool(
        _check_and_store_photo,
        content,
        content_type,
        current_user,
        user_service,
        storage_service,
    )


@router.delete(
    "/me/photo",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete profile photo",
    responses=refusals(*SIGNED_IN, CSRF_REFUSED),
)
def delete_photo(
    current_user: CurrentUserFresh,
    user_service: Annotated[UserService, Depends(get_user_service)],
    storage_service: Annotated[StorageService | None, Depends(get_storage_service)],
) -> None:
    """Remove user profile photo.

    :param current_user: Authenticated user
    :param user_service: User service
    :param storage_service: Storage service
    """
    if not current_user.photo_url:
        # A 204 either way, so without this the no-op looks like a deletion.
        logger.debug(
            "Photo delete was a no-op",
            extra={"event": "photo_delete_noop", "user_id": str(current_user.id)},
        )
        return

    # The DB record goes first: the object is deleted only once no row points at it.
    replaced = user_service.replace_photo_key(current_user.id, None)
    if replaced is None:
        # Deleted meanwhile: the photo went with the account, so the 204 stands.
        return
    _discard_photo(storage_service, replaced.previous_key)
    logger.info(
        "Profile photo deleted",
        extra={"event": "photo_deleted", "user_id": str(current_user.id)},
    )


@router.get(
    "/{user_id}/photo",
    summary="Get a user's profile photo",
    response_class=Response,
    responses={200: {"content": _PHOTO_CONTENT}, **refusals(Refusal(404, _PHOTO_NOT_FOUND))},
)
@limiter.limit(LIMIT_PHOTO)
def get_user_photo(
    request: Request,
    user_id: UUID,
    user_service: Annotated[UserService, Depends(get_user_service)],
    storage_service: Annotated[StorageService | None, Depends(get_storage_service)],
) -> Response:
    """Stream a user's profile photo from private storage.

    Public endpoint: image tags cannot send auth headers, and avatars are shown
    for every project member. Returns 404 when the user has no photo or storage
    is unavailable.

    :param request: FastAPI request (for rate limiting)
    :param user_id: User whose photo to serve
    :param user_service: User service for the photo key lookup
    :param storage_service: Storage service (None when not configured)
    :return: The image streamed from the bucket, with public caching headers
    """
    if storage_service is None:
        _photo_not_found("no_storage", user_id)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_PHOTO_NOT_FOUND)

    photo_key = user_service.read_photo_key(user_id)
    if not photo_key:
        _photo_not_found("no_user_or_key", user_id)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_PHOTO_NOT_FOUND)

    # A storage fault must not surface here: this endpoint is public, and the error
    # behind a storage exception can name the bucket host and object key.
    try:
        stored = storage_service.open(photo_key)
    except StorageError as err:
        # The bucket layer already logged the fault with its own s3_open_failed event;
        # this only records that the caller was answered 404 because of it.
        _photo_not_found("storage_error", user_id)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_PHOTO_NOT_FOUND) from err

    if stored is None:
        _photo_not_found("object_missing", user_id)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_PHOTO_NOT_FOUND)

    # The version has to match the key being served, not merely be present. This route
    # always serves whatever photo the account holds now, so a stale or invented `v`
    # names bytes that already changed once and can change again. Pinning it for a
    # year would leave a shared cache handing out a replaced avatar under that URL.
    cache_control = (
        _VERSIONED_PHOTO_CACHE_CONTROL
        if request.query_params.get("v") == photo_version(photo_key)
        else _UNVERSIONED_PHOTO_CACHE_CONTROL
    )
    return StoredObjectResponse(stored, headers={"Cache-Control": cache_control})
