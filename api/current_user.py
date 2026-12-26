"""Authentication dependencies for FastAPI.

This module provides authentication-related dependencies following
the Dependency Inversion Principle (DIP). The Session dependency is
injected, and UserService is created with this injected dependency.
"""

import logging
from typing import Annotated
from uuid import UUID

from fastapi import Cookie, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from fastapi.security import OAuth2PasswordBearer
from sqlmodel import Session

from api.auth.cookies import ACCESS_COOKIE
from api.auth.jwt import TokenError, TokenPayload, decode_access_token, decode_token
from api.auth.revocation_store import RevocationStore, get_revocation_store
from api.config import get_settings
from api.db.models import User
from api.db.session import DbSession
from api.observability.logging_context import set_user_id
from api.openapi_responses import Refusal
from api.services.user_cache import CachedUserData, UserCacheStore, get_user_cache
from api.services.user_service import UserService
from api.store_threads import run_in_store_thread

logger = logging.getLogger("api.security")

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)

_NOT_AUTHENTICATED_DETAIL = "Not authenticated"
INVALID_CREDENTIALS_DETAIL = "Could not validate credentials"

# What every route that takes one of the dependencies below can answer.
SIGNED_IN = (Refusal(401, _NOT_AUTHENTICATED_DETAIL), Refusal(401, INVALID_CREDENTIALS_DETAIL))


def unauthorized(detail: str) -> HTTPException:
    """Build the 401 of a request whose token is missing or refused.

    :param detail: What the answer says.
    :return: The exception to raise, with the ``Bearer`` challenge.
    """
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _get_access_token(
    cookie_token: Annotated[str | None, Cookie(alias=ACCESS_COOKIE)] = None,
    bearer_token: Annotated[str | None, Depends(oauth2_scheme)] = None,
) -> str:
    """Return the access token from the session cookie, else the Bearer header.

    The cookie is the primary transport for the browser SPA; the Authorization header
    stays as a fallback for programmatic clients and the test suite.

    :param cookie_token: Access token from the HttpOnly session cookie.
    :param bearer_token: Access token from the Authorization header.
    :return: The access token to validate.
    :raises HTTPException: 401 when neither transport carries a token.
    """
    token = cookie_token or bearer_token
    if token is None:
        # DEBUG: every signed-out visitor causes it.
        logger.debug("Token rejected", extra={"event": "token_rejected", "reason": "missing_token"})
        raise unauthorized(_NOT_AUTHENTICATED_DETAIL)
    return token


def _log_user_missing(user_id: UUID) -> None:
    """Log a token that validated for a user who is not in the database.

    Deleting an account sets a cutoff that invalidates its tokens (``delete_current_user``
    in ``api/routes/users.py``), so such a token means the cutoff is missing. Hence the
    warning.

    :param user_id: User ID carried by the token.
    """
    logger.warning(
        "Token rejected",
        extra={"event": "token_rejected", "reason": "user_not_found", "user_id": str(user_id)},
    )


def _user_id_from_token(token: str, store: RevocationStore) -> UUID:
    """Return the user id of a valid access token.

    :param token: JWT access token.
    :param store: Revocation store consulted during token validation.
    :return: User ID carried by the token.
    :raises HTTPException: 401 if the token is refused.
    """
    try:
        return decode_access_token(token, store)
    except TokenError as e:
        raise unauthorized(INVALID_CREDENTIALS_DETAIL) from e


def _read_user(session: Session, user_id: UUID) -> User | None:
    """Load a user and give the connection back in the same worker-thread call.

    A release in a second call needs a worker thread again, and requests that wait for a
    connection can hold every one.

    :param session: The request's session.
    :param user_id: Whose row to read.
    :return: The user, detached with its columns loaded, or None when there is no such user.
    """
    service = UserService(session)
    try:
        return service.get_by_id(user_id)
    finally:
        service.release_connection()


async def _load_user(session: Session, user_id: UUID) -> User:
    """Load the user a valid token names, in an ordinary worker thread.

    Not in a store thread: a slow database would hold the threads the counts wait for.

    :param session: The request's session.
    :param user_id: User ID carried by the token.
    :return: The user, detached from the session.
    :raises HTTPException: 401 if there is no such user.
    """
    user = await run_in_threadpool(_read_user, session, user_id)
    if user is None:
        _log_user_missing(user_id)
        raise unauthorized(INVALID_CREDENTIALS_DETAIL)
    return user


def _check_token_and_cache(
    token: str, store: RevocationStore, cache: UserCacheStore
) -> tuple[UUID, CachedUserData | None]:
    """Check the token, then look its user up in the cache. Blocking.

    :param token: JWT access token.
    :param store: Revocation store consulted during token validation.
    :param cache: User profile cache.
    :return: User ID carried by the token, and the cached snapshot or None.
    :raises HTTPException: 401 if the token is refused.
    """
    user_id = _user_id_from_token(token, store)

    cached = cache.get(user_id)
    if cached is not None and cached.id != user_id:
        logger.warning(
            "user cache id mismatch; treating as miss",
            extra={"event": "user_cache_id_mismatch", "user_id": str(user_id)},
        )
        cached = None
    return user_id, cached


async def get_current_user(
    token: Annotated[str, Depends(_get_access_token)],
    session: DbSession,
    store: Annotated[RevocationStore, Depends(get_revocation_store)],
    cache: Annotated[UserCacheStore, Depends(get_user_cache)],
) -> User:
    """Return the authenticated user, served from cache when possible.

    On a cache hit a transient ``User`` is rebuilt from the cached snapshot and
    the database is not touched. On a miss the user is loaded from the DB and the
    snapshot is cached. Revocation checks run *before* the cache, so token
    invalidation is unaffected. Redis is asked in store threads and the database in
    a worker thread, and the session is closed before the snapshot goes to Redis, so
    the request holds no connection meanwhile.

    :param token: JWT access token.
    :param session: Injected database session (used only on a miss).
    :param store: Revocation store consulted during token validation.
    :param cache: User profile cache.
    :return: Authenticated ``User`` (transient on a hit, detached on a miss).
    :raises HTTPException: 401 if the token is invalid or the user is not found.
    """
    user_id, cached = await run_in_store_thread(_check_token_and_cache, token, store, cache)
    if cached is not None:
        user = cached.to_user()
    else:
        user = await _load_user(session, user_id)
        snapshot = CachedUserData.from_user(user)
        await run_in_store_thread(cache.set, snapshot, get_settings().user_cache_ttl_seconds)

    set_user_id(str(user.id))
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]

# The caller's own access token, the one ``CurrentUser`` validates: the session cookie
# first, else the Bearer header. For code that acts with the caller's own permissions. It
# only extracts the token and is not proof of authentication: a route still needs
# ``CurrentUser``.
AccessToken = Annotated[str, Depends(_get_access_token)]


async def get_current_user_fresh(
    token: Annotated[str, Depends(_get_access_token)],
    session: DbSession,
    store: Annotated[RevocationStore, Depends(get_revocation_store)],
) -> User:
    """Return the authenticated user always loaded fresh from the DB (no cache).

    Used by mutating endpoints: they need a ``User`` they can save again and the real
    ``hashed_password``, neither of which the cache provides.

    The session is closed once the user is loaded, so the request holds no connection while it
    counts an attempt in Redis, checks a password or asks the storage. The user is detached with
    its columns loaded; saving it attaches it to the session again.

    :param token: JWT access token.
    :param session: Injected database session.
    :param store: Revocation store consulted during token validation.
    :return: Authenticated ``User``, detached from the session.
    :raises HTTPException: 401 if the token is invalid or the user is not found.
    """
    user_id = await run_in_store_thread(_user_id_from_token, token, store)

    user = await _load_user(session, user_id)
    set_user_id(str(user.id))
    return user


CurrentUserFresh = Annotated[User, Depends(get_current_user_fresh)]


def get_current_token_payload(
    token: Annotated[str, Depends(_get_access_token)],
    store: Annotated[RevocationStore, Depends(get_revocation_store)],
) -> TokenPayload:
    """Extract and validate token payload from JWT.

    Used for logout to get JTI without loading user from DB.

    :param token: JWT access token from Authorization header
    :param store: Revocation store consulted during token validation
    :return: TokenPayload with user_id, jti, and sid
    :raises HTTPException: 401 if token invalid
    """
    try:
        return decode_token(token, "access", store)
    except TokenError as e:
        raise unauthorized(INVALID_CREDENTIALS_DETAIL) from e
