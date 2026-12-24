"""Password reset business logic service."""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import update
from sqlmodel import Session, col, select

from api.auth.password import hash_password
from api.config import get_settings
from api.db.models import PasswordResetToken, User
from api.db.utils import utc_now
from api.exceptions import InvalidResetTokenError, ResetTokenExpiredError
from api.services.base import BaseService
from api.services.query_helpers import select_account_by_email
from api.services.token_hash import hash_token
from api.services.user_cache import UserCacheStore

logger = logging.getLogger("api.service.password_reset")

# Entropy for the raw reset token; token_urlsafe(32) yields a ~43-character string.
_TOKEN_BYTES = 32

# One opaque message for unknown, used, and expired tokens so a caller cannot
# tell them apart (avoids a token-state oracle).
_INVALID_MESSAGE = "Invalid or expired reset token"


class PasswordResetService(BaseService):
    """Issue and redeem single-use, expiring password-reset tokens.

    Only the SHA-256 hash of each token is stored; the raw token lives only long
    enough to be emailed. The service does not end the user's sessions; the route does,
    with a cutoff around the write.
    """

    def __init__(self, session: Session, user_cache: UserCacheStore | None = None) -> None:
        """Initialize with a DB session and an optional user cache.

        :param session: SQLModel session for database operations.
        :param user_cache: Cache to invalidate after a password reset.
        """
        super().__init__(session)
        self._user_cache = user_cache

    def create_reset_token(self, email: str) -> str | None:
        """Issue a reset token for the given email, if a matching user exists.

        Any outstanding tokens for the user are invalidated first, so only the
        newest link works. Only the token hash is persisted; the raw token lives
        only inside the returned URL.

        The query that finds the account also locks its row until the commit (FOR NO KEY
        UPDATE), so two requests for one address take turns and the second one sees the
        token of the first. The user is locked before the tokens, the order of
        :meth:`reset_password` and of an account deletion. SQLite ignores the lock.

        :param email: Email address from the forgot-password request.
        :return: The full password-reset URL to email, or None when no user has
            that email. The caller must respond identically either way to avoid
            user enumeration.
        """
        statement = select_account_by_email(email).with_for_update(key_share=True)
        user = self._session.exec(statement).first()
        if user is None:
            logger.info(
                "Password reset requested for unknown email",
                extra={"event": "password_reset_unknown_email"},
            )
            return None

        self._invalidate_outstanding(user)

        settings = get_settings()
        raw_token = secrets.token_urlsafe(_TOKEN_BYTES)
        ttl = timedelta(minutes=settings.password_reset_token_ttl_minutes)
        token = PasswordResetToken(
            user_id=user.id,
            token_hash=hash_token(raw_token),
            expires_at=utc_now() + ttl,
        )
        # Commits the invalidations queued above together with the new token.
        self._save_and_refresh(token)
        logger.info(
            "Password reset token created",
            extra={"event": "password_reset_token_created", "user_id": str(user.id)},
        )
        return f"{settings.frontend_base_url}/reset-password?token={raw_token}"

    def resolve_valid_token(self, token: str) -> User:
        """Resolve a reset token to its user without consuming it.

        Split out of :meth:`reset_password` so a caller can place its own side effects
        between validation and the write. The reset route records the session cutoff in
        that gap: doing it first means a revocation-store fault leaves the password
        unchanged and the token unspent, instead of committing a new password while
        every pre-reset session stays valid.

        :param token: The raw reset token from the reset link.
        :return: The user the token belongs to.
        :raises InvalidResetTokenError: If the token is unknown or already used.
        :raises ResetTokenExpiredError: If the token has expired.
        """
        record = self._get_valid_record(token)
        return self._get_token_user(record)

    def reset_password(self, token: str, new_password: str, resolved: User | None = None) -> User:
        """Consume a reset token and set the user's new password.

        The token is re-validated here, so a caller that already ran
        :meth:`resolve_valid_token` still cannot redeem one that was spent in between, and it
        is claimed in the transaction of the write, so one link sets one password.

        A completed reset also confirms the address. Receiving the link proves control
        of the inbox exactly as an activation link does, so demanding a second proof
        would be ceremony, and it is what makes reclaiming an account somebody else
        pre-registered a single step. It also retires every outstanding activation
        token in one move, since redemption is refused once the address is verified.
        Leaving them live would let a link minted before the reset put the password and
        names back afterwards.

        Which makes an activation an operation this can collide with, so the write
        goes through :meth:`_claim_account` rather than straight onto the loaded row.

        The connection is released whatever the outcome, because the caches and the store
        that are asked next can wait for Redis.

        :param token: The raw reset token from the reset link.
        :param new_password: The new plaintext password (already strength-checked).
        :param resolved: The account as :meth:`resolve_valid_token` returned it, for a caller
            that has released the connection since. The row is read again here, so only this copy
            tells whether an activation confirmed the address in between.
        :return: The updated user, detached from the session.
        :raises InvalidResetTokenError: If the token is unknown, already used, or an
            activation confirmed the account first.
        :raises ResetTokenExpiredError: If the token has expired.
        """
        try:
            record = self._get_valid_record(token)
            user = self._get_token_user(record)

            verified_at = (resolved or user).email_verified_at
            self._claim_account(user.id, verified_at, hash_password(new_password))
            self._claim_token(record)
            self._session.commit()
            self._session.refresh(user)
        finally:
            self.release_connection()

        if self._user_cache is not None:
            self._user_cache.invalidate(user.id)

        logger.info(
            "Password reset completed",
            extra={"event": "password_reset_completed", "user_id": str(user.id)},
        )
        return user

    def _claim_account(
        self, user_id: UUID, verified_at: datetime | None, hashed_password: str
    ) -> None:
        """Write the new password, unless the account was confirmed first.

        A conditional UPDATE rather than a read-then-write, the same discipline
        :meth:`api.services.email_verification_service.EmailVerificationService.activate`
        uses. A reset and an activation both prove control of the same mailbox and both
        set ``email_verified_at``, so an activation can commit in the gap between the
        row being loaded and this write. bcrypt alone holds that gap open for a few
        hundred milliseconds. Writing by primary key would replace the password the
        activation had just chosen, after its caller was told the account was confirmed
        and could sign in, leaving them with credentials that no longer work.

        The extra predicate is added only when the row looked unverified. An account
        that was already confirmed when the token resolved has no activation in flight
        against it, since redemption is refused once ``email_verified_at`` is set, so the
        plain write by id is correct. For such an account :meth:`_claim_token` decides which
        of two resets with one link wins.

        :param user_id: The account the reset token belongs to.
        :param verified_at: When the address was confirmed, as read when the token resolved.
        :param hashed_password: bcrypt hash of the new password.
        :raises InvalidResetTokenError: If an activation, or another reset, confirmed the
            account first.
        """
        values: dict[str, object] = {"hashed_password": hashed_password}
        claim = update(User).where(col(User.id) == user_id)
        if verified_at is None:
            values["email_verified_at"] = utc_now()
            claim = claim.where(col(User.email_verified_at).is_(None))

        result = self._session.exec(claim.values(**values))
        if result.rowcount != 1:
            # The other write got there first, so it decided the credentials and this
            # reset must leave them alone. Reporting success would be worse than the
            # refusal: the caller would be told a password was set that they then
            # cannot sign in with. This reset leaves its token unspent, so after an
            # activation the same link works again: the account is verified by now, which
            # puts the retry on the uncontested branch above.
            raise InvalidResetTokenError(_INVALID_MESSAGE)

    def _claim_token(self, record: PasswordResetToken) -> None:
        """Mark the token used, unless another redemption or a newer link did so first.

        It runs after :meth:`_claim_account`, so rows are locked in the order in which the
        deletion of an account locks them: the user, then the tokens.

        :param record: The token being redeemed.
        :raises InvalidResetTokenError: If the token is used by now. The caller's transaction
            is rolled back, the password with it.
        """
        result = self._session.exec(
            update(PasswordResetToken)
            .where(
                col(PasswordResetToken.id) == record.id, col(PasswordResetToken.used_at).is_(None)
            )
            .values(used_at=utc_now())
        )
        if result.rowcount != 1:
            raise InvalidResetTokenError(_INVALID_MESSAGE)

    def _get_valid_record(self, token: str) -> PasswordResetToken:
        """Look up a reset token and reject it unless it is unused and unexpired.

        :param token: The raw reset token from the reset link.
        :return: The matching token record.
        :raises InvalidResetTokenError: If the token is unknown or already used.
        :raises ResetTokenExpiredError: If the token has expired.
        """
        record = self._session.exec(
            select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_token(token))
        ).first()

        if record is None or record.used_at is not None:
            raise InvalidResetTokenError(_INVALID_MESSAGE)
        if record.expires_at < utc_now():
            raise ResetTokenExpiredError(_INVALID_MESSAGE)
        return record

    def _get_token_user(self, record: PasswordResetToken) -> User:
        """Load the user a token record points at.

        :param record: A validated reset-token record.
        :return: The user that requested the reset.
        :raises InvalidResetTokenError: If the user no longer exists.
        """
        user = self._session.get(User, record.user_id)
        if user is None:
            raise InvalidResetTokenError(_INVALID_MESSAGE)
        return user

    def _invalidate_outstanding(self, user: User) -> None:
        """Queue all of the user's not-yet-used tokens to be marked used.

        The change is flushed by the caller's commit, keeping invalidation and
        new-token creation in a single transaction.

        :param user: The user whose outstanding tokens should be invalidated.
        """
        statement = select(PasswordResetToken).where(
            PasswordResetToken.user_id == user.id,
            col(PasswordResetToken.used_at).is_(None),
        )
        now = utc_now()
        for token in self._session.exec(statement).all():
            token.used_at = now
            self._session.add(token)
