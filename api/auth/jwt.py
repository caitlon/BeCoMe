"""JWT token creation and decoding with refresh token support."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from jwt import (
    ExpiredSignatureError,
    InvalidAlgorithmError,
    InvalidSignatureError,
    InvalidTokenError,
)

from api.auth.revocation_store import RevocationStore, RevocationStoreError
from api.config import get_settings

logger = logging.getLogger("api.security")

ALGORITHM = "HS256"

# Refusals that are ordinary traffic, not a signal. An access token expires every 15
# minutes, so every active session hits ``expired``, and so does every stale browser tab.
# A string that is no token at all is ``malformed``, and it says nothing. Logged at DEBUG
# so the refusals that do mean something, a revoked token, an unreachable store or a
# token signed with another key, stay visible in a stream filtered to WARNING.
_ROUTINE_REJECTIONS = frozenset({"expired", "malformed", "invalid_user_id"})

_STORE_UNAVAILABLE_DETAIL = "Revocation store unavailable"
_REVOKED_DETAIL = "Token has been revoked"


class TokenError(Exception):
    """Raised when token validation fails."""


def _undecodable_reason(exc: InvalidTokenError) -> str:
    """Name why PyJWT refused a token.

    PyJWT checks the signature before the claims, so an expired token signed with another
    key is ``bad_signature``.

    :param exc: The error ``jwt.decode`` raised.
    :return: ``expired``; ``bad_signature`` for a token that is not signed with the
        application's key and algorithm, which means a changed secret or a token made
        elsewhere; ``malformed`` for a string that is no token, and for a signed token
        whose claims are refused, such as one with no expiry or issued in the future.
    """
    if isinstance(exc, ExpiredSignatureError):
        return "expired"
    if isinstance(exc, (InvalidSignatureError, InvalidAlgorithmError)):
        return "bad_signature"
    return "malformed"


def _reject(reason: str, message: str, **fields: object) -> TokenError:
    """Log a refused token and build the error to raise.

    The token string never reaches the record, only why it was refused and the
    opaque identifiers needed to correlate the refusal with the session it came from.

    :param reason: Machine-readable cause, e.g. ``jti_revoked``.
    :param message: Message carried by the raised :class:`TokenError`.
    :param fields: Extra context to attach to the record.
    :return: The error the caller should raise.
    """
    level = logging.DEBUG if reason in _ROUTINE_REJECTIONS else logging.WARNING
    logger.log(
        level,
        "Token rejected",
        extra={"event": "token_rejected", "reason": reason, **fields},
    )
    return TokenError(message)


@dataclass(frozen=True)
class TokenPair:
    """Access and refresh token pair."""

    access_token: str
    refresh_token: str
    expires_in: int  # Access token lifetime in seconds
    jti: str  # Shared jti of this access/refresh pair
    sid: str  # Session id shared across the whole rotation family


@dataclass(frozen=True)
class TokenPayload:
    """Decoded token payload."""

    user_id: UUID
    jti: str
    sid: str  # Session id, empty for legacy tokens minted before sessions
    issued_at: datetime


def _issue_times(issued_at: datetime | None, lifetime: timedelta) -> dict[str, float | datetime]:
    """Build the ``iat`` and ``exp`` claims of a token.

    PyJWT cuts a ``datetime`` to the whole second, so ``iat`` is passed as a number: the
    comparison with the user's cutoff needs the order within one second. The lifetime always
    runs from now, because a refreshed pair keeps the issue time of the session's sign-in.

    :param issued_at: Moment the cutoff is compared with, now when omitted.
    :param lifetime: How long the token is valid from now.
    :return: The two claims.
    """
    now = datetime.now(UTC)
    return {"iat": (issued_at or now).timestamp(), "exp": now + lifetime}


def create_access_token(
    user_id: UUID,
    sid: str | None = None,
    jti: str | None = None,
    issued_at: datetime | None = None,
) -> str:
    """Create a JWT access token for a user.

    :param user_id: User's UUID
    :param sid: Session id shared with the paired refresh token (generated if omitted)
    :param jti: Optional JWT ID (generated if not provided)
    :param issued_at: Moment the cutoff is compared with, see :func:`create_token_pair`
    :return: Encoded JWT token string
    """
    settings = get_settings()
    payload = {
        "sub": str(user_id),
        **_issue_times(issued_at, timedelta(minutes=settings.access_token_expire_minutes)),
        "jti": jti or uuid4().hex,
        "sid": sid or uuid4().hex,
        "type": "access",
    }
    encoded: str = jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)
    return encoded


def create_refresh_token(
    user_id: UUID, sid: str | None = None, issued_at: datetime | None = None
) -> tuple[str, str]:
    """Create a JWT refresh token for a user.

    :param user_id: User's UUID
    :param sid: Session id for the rotation family (generated if omitted)
    :param issued_at: Moment the cutoff is compared with, see :func:`create_token_pair`
    :return: Tuple of (encoded token, jti)
    """
    settings = get_settings()
    jti = uuid4().hex
    payload = {
        "sub": str(user_id),
        **_issue_times(issued_at, timedelta(days=settings.refresh_token_expire_days)),
        "jti": jti,
        "sid": sid or uuid4().hex,
        "type": "refresh",
    }
    encoded: str = jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)
    return encoded, jti


def create_token_pair(
    user_id: UUID, sid: str | None = None, issued_at: datetime | None = None
) -> TokenPair:
    """Create both access and refresh tokens for a user.

    Both tokens share one ``sid`` (the rotation family) and one ``jti``. Pass an
    existing ``sid`` to keep a rotated pair in the same family; omit it at login to
    start a fresh family.

    ``issued_at`` is what a password change compares with its cutoff, so a route passes the
    moment that vouches for the pair: at login the one before the password is checked, at a
    refresh the issue time of the presented token. A change that completes meanwhile then
    refuses the pair.

    :param user_id: User's UUID
    :param sid: Session id to continue, or ``None`` to start a new family
    :param issued_at: Moment the cutoff is compared with, now when omitted. The lifetime of
        both tokens runs from now whatever it is
    :return: TokenPair with both tokens plus the shared jti and sid
    """
    settings = get_settings()
    session_id = sid or uuid4().hex
    refresh_token, jti = create_refresh_token(user_id, session_id, issued_at)
    access_token = create_access_token(user_id, session_id, jti, issued_at)
    logger.debug(
        "Token pair issued",
        extra={
            "event": "token_pair_issued",
            "user_id": str(user_id),
            "sid": session_id,
            "jti": jti,
            "expires_in": settings.access_token_expire_minutes * 60,
            "continued": sid is not None,
        },
    )
    return TokenPair(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=settings.access_token_expire_minutes * 60,
        jti=jti,
        sid=session_id,
    )


def _ensure_session_not_revoked(store: RevocationStore, sid: str, jti: str) -> None:
    """Refuse a token whose session was revoked (fail-closed: a store error becomes a 401).

    :param store: Revocation store consulted for the session id
    :param sid: Session id carried by the token
    :param jti: Token ID, attached to the rejection record
    :raises TokenError: If the session is revoked or the store is unavailable
    """
    try:
        session_revoked = store.is_session_revoked(sid)
    except RevocationStoreError as e:
        raise _reject(
            "store_unavailable", _STORE_UNAVAILABLE_DETAIL, op="is_session_revoked"
        ) from e
    if session_revoked:
        raise _reject("session_revoked", _REVOKED_DETAIL, jti=jti, sid=sid)


def decode_token(token: str, expected_type: str, store: RevocationStore) -> TokenPayload:
    """Decode and validate a JWT token.

    :param token: JWT token string
    :param expected_type: Expected token type ('access' or 'refresh')
    :param store: Revocation store consulted for the token's JTI
    :return: TokenPayload with decoded data
    :raises TokenError: If token is invalid, expired, or revoked
    """
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[ALGORITHM],
            options={
                "verify_exp": True,
                "verify_iat": True,
                "require": ["exp", "iat"],
            },
        )

        token_type: str | None = payload.get("type")
        if token_type != expected_type:
            raise _reject(
                "type_mismatch",
                f"Invalid token type: expected {expected_type}",
                expected_type=expected_type,
            )

        jti: str | None = payload.get("jti")
        if not jti:
            raise _reject("missing_jti", "Missing token ID", expected_type=expected_type)

        # Check revocation store (fail-closed: a store error becomes a 401)
        try:
            revoked = store.is_jti_revoked(jti)
        except RevocationStoreError as e:
            raise _reject(
                "store_unavailable", _STORE_UNAVAILABLE_DETAIL, op="is_jti_revoked"
            ) from e
        if revoked:
            raise _reject("jti_revoked", _REVOKED_DETAIL, jti=jti)

        # Reject any token whose session (sid) was revoked. Refresh-token reuse
        # revokes the whole family, so a stolen token cannot outlive detection.
        sid: str | None = payload.get("sid")
        if sid:
            _ensure_session_not_revoked(store, sid, jti)

        user_id_str: str | None = payload.get("sub")
        if not user_id_str:
            raise _reject("missing_sub", "Missing user ID in token", expected_type=expected_type)
        user_id = UUID(user_id_str)

        # Reject tokens issued before the user's valid_after cutoff (M1): a password
        # change or reset invalidates every token minted earlier.
        try:
            valid_after = store.get_user_valid_after(user_id)
        except RevocationStoreError as e:
            raise _reject(
                "store_unavailable", _STORE_UNAVAILABLE_DETAIL, op="get_user_valid_after"
            ) from e
        issued_at = datetime.fromtimestamp(payload["iat"], tz=UTC)
        if valid_after is not None and issued_at < valid_after:
            raise _reject(
                "issued_before_valid_after",
                _REVOKED_DETAIL,
                jti=jti,
                user_id=str(user_id),
            )

        return TokenPayload(user_id=user_id, jti=jti, sid=sid or "", issued_at=issued_at)
    except InvalidTokenError as e:
        raise _reject(
            _undecodable_reason(e), "Invalid or expired token", expected_type=expected_type
        ) from e
    except ValueError as e:
        raise _reject(
            "invalid_user_id", "Invalid user ID in token", expected_type=expected_type
        ) from e


def decode_access_token(token: str, store: RevocationStore) -> UUID:
    """Decode and validate a JWT access token.

    :param token: JWT token string
    :param store: Revocation store consulted for the token's JTI
    :return: User UUID from token
    :raises TokenError: If token is invalid, expired, or revoked
    """
    payload = decode_token(token, "access", store)
    return payload.user_id


def decode_refresh_token(token: str, store: RevocationStore) -> TokenPayload:
    """Decode and validate a JWT refresh token.

    :param token: JWT token string
    :param store: Revocation store consulted for the token's JTI
    :return: TokenPayload with user_id, jti, and sid
    :raises TokenError: If token is invalid, expired, or revoked
    """
    return decode_token(token, "refresh", store)


def session_id_from_access_token(token: str) -> str | None:
    """Return the session id an access token carries, without consulting the store.

    Written for the CSRF middleware, which runs before routing and only needs to know
    *which session* a request would authenticate as, so it can derive that session's
    expected token. The signature is still verified, since otherwise a caller could name
    any session, but expiry, revocation, and the per-user cutoff are not, because those
    are the authentication layer's job and checking them here would put three Redis round
    trips in front of every mutating request. A token that fails any of them is refused a
    few milliseconds later by :func:`decode_token`, and letting it reach that refusal with
    the CSRF check already applied is strictly the stricter order.

    :param token: Raw access token from the session cookie.
    :return: The session id, or None when the token is unreadable, is not an access
        token, or predates sessions (no ``sid`` claim).
    """
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[ALGORITHM],
            options={"verify_exp": False, "require": ["exp", "iat"]},
        )
    except InvalidTokenError:
        return None
    if payload.get("type") != "access":
        return None
    sid = payload.get("sid")
    return sid if isinstance(sid, str) and sid else None


def refresh_token_ttl_seconds() -> int:
    """Return the refresh-token lifetime in seconds.

    Used as the TTL for revocation and session records so they outlive every token
    they must invalidate but do not linger in the store forever.

    :return: Refresh-token lifetime in seconds.
    """
    return get_settings().refresh_token_expire_days * 86400


def revoke_token(jti: str, store: RevocationStore) -> None:
    """Revoke a token by recording its JTI in the revocation store.

    Revokes for the full refresh token lifetime so that any refresh token
    sharing this JTI cannot be used after revocation, even if revocation was
    initiated using an access token.

    :param jti: JWT ID to revoke
    :param store: Revocation store to record the JTI in
    """
    store.revoke_jti(jti, refresh_token_ttl_seconds())
    logger.debug("Token revoked", extra={"event": "token_revoked", "jti": jti})


@contextmanager
def ending_earlier_sessions(user_id: UUID, store: RevocationStore) -> Iterator[None]:
    """Set the user's cutoff before and after the new password is written in the block.

    The first cutoff comes before the write, so a store fault leaves the password as it was.
    The second one covers a session that starts while the password is being written. A store
    fault there is logged as an error and not raised: a written password stays written, and a
    failed write has an error of its own.

    :param user_id: User whose password is being changed
    :param store: Revocation store that holds the cutoff
    :raises RevocationStoreError: If the first cutoff cannot be recorded
    """
    store.set_user_valid_after(user_id, datetime.now(UTC))
    try:
        yield
    finally:
        try:
            store.set_user_valid_after(user_id, datetime.now(UTC))
        except RevocationStoreError:
            # The store logs its outage as a warning, and only an error reaches Sentry.
            logger.exception(
                "Session cutoff not repeated after a password write",
                extra={"event": "session_cutoff_repeat_failed", "user_id": str(user_id)},
            )
