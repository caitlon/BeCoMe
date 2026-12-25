"""User business logic service."""

import logging
from collections.abc import Collection
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from api.auth.password import hash_password, verify_password
from api.db.models import ExpertOpinion, User
from api.exceptions import CurrentPasswordIncorrectError, InvalidCredentialsError, UserExistsError
from api.services.base import BaseService
from api.services.calculation_service import CalculationService
from api.services.query_helpers import select_account_by_email
from api.services.user_cache import UserCacheStore

logger = logging.getLogger("api.service.user")

# Precomputed bcrypt hash verified when an account is missing, so a login for an unknown
# email costs the same time as a wrong password and cannot be told apart by timing.
_DUMMY_PASSWORD_HASH = hash_password("not-a-real-password-timing-equalizer")


class PhotoKeyUnconfirmedError(Exception):
    """Raised when a photo key commit failed and the row cannot be read back."""


@dataclass(frozen=True, slots=True)
class PhotoReplacement:
    """What a change of an account's photo key did.

    :param user: The account with the new key, detached from the session.
    :param previous_key: Key the row held just before the change, or None.
    """

    user: User
    previous_key: str | None


class UserService(BaseService):
    """Service for user-related operations."""

    def __init__(self, session: Session, user_cache: UserCacheStore | None = None) -> None:
        """Initialize with a DB session and an optional user cache.

        :param session: SQLModel session for database operations.
        :param user_cache: Cache to invalidate on mutations; ``None`` disables it.
        """
        super().__init__(session)
        self._user_cache = user_cache

    def _invalidate_cache(self, user_id: UUID) -> None:
        """Drop the cached snapshot for ``user_id`` when a cache is configured.

        The change is committed by then, and the cache can wait for Redis, so the connection is
        released first. That detaches what the session has loaded.

        :param user_id: ID of the user whose cached snapshot should be dropped.
        """
        if self._user_cache is not None:
            self.release_connection()
            self._user_cache.invalidate(user_id)

    def _lock_user(self, user_id: UUID, *, key_share: bool) -> User | None:
        """Lock the account's row (``key_share``: FOR NO KEY UPDATE) and read it again."""
        statement = (
            select(User)
            .where(User.id == user_id)
            .with_for_update(key_share=key_share)
            .execution_options(populate_existing=True)
        )
        return self._session.exec(statement).first()

    def create_user(
        self,
        email: str,
        password: str,
        first_name: str,
        last_name: str,
    ) -> User:
        """Create a new user account.

        :param email: User email address (will be normalized to lowercase)
        :param password: Plain text password (will be hashed)
        :param first_name: User's first name
        :param last_name: User's last name
        :return: Created User instance
        :raises UserExistsError: If email already registered
        """
        normalized_email = email.lower()
        existing = self.get_by_email(normalized_email)
        if existing:
            raise UserExistsError(f"User with email {normalized_email} already exists")

        user = User(
            email=normalized_email,
            hashed_password=hash_password(password),
            first_name=first_name,
            last_name=last_name,
        )
        saved = self._save_and_refresh(user)
        logger.info(
            "User created",
            extra={
                "event": "user_created",
                "user_id": str(saved.id),
            },
        )
        return saved

    def get_by_email(self, email: str) -> User | None:
        """Find user by email address.

        :param email: Email to search for (case-insensitive)
        :return: User if found, None otherwise
        """
        return self._session.exec(select_account_by_email(email)).first()

    def get_by_id(self, user_id: UUID) -> User | None:
        """Find user by ID.

        :param user_id: User UUID
        :return: User if found, None otherwise
        """
        return self._session.get(User, user_id)

    def read_photo_key(self, user_id: UUID) -> str | None:
        """Read the storage key of a user's photo, then close the session.

        The caller goes on to wait for the bucket and to send the photo at the client's pace.
        A session left open for that time would hold a pool connection and its transaction.
        Closing it also detaches every object it has loaded, so call this only where the
        request needs nothing else from the database.

        :param user_id: User UUID
        :return: Object key, or None when there is no such user or no photo
        """
        user = self.get_by_id(user_id)
        photo_key = user.photo_url if user else None
        self._session.close()
        return photo_key

    def authenticate(self, email: str, password: str) -> User:
        """Authenticate user with email and password.

        The connection is released once the account is read: the password check is slow, and
        the sign-in asks Redis next, whatever the outcome.

        :param email: User email
        :param password: Plain text password
        :return: Authenticated User, detached from the session
        :raises InvalidCredentialsError: If email not found or password incorrect
        """
        try:
            user = self.get_by_email(email)
        finally:
            self.release_connection()
        if not user:
            # Run a bcrypt verification anyway so a missing account is indistinguishable
            # from a wrong password by response time (no user-enumeration oracle).
            verify_password(password, _DUMMY_PASSWORD_HASH)
            raise InvalidCredentialsError(
                "Invalid email or password",
                email=email,
                reason="user_not_found",
            )
        if not verify_password(password, user.hashed_password):
            raise InvalidCredentialsError(
                "Invalid email or password",
                email=email,
                reason="invalid_password",
            )
        return user

    def update_user(
        self,
        user: User,
        first_name: str | None = None,
        last_name: str | None = None,
        assistant_objection: bool | None = None,
    ) -> User:
        """Update user profile fields.

        :param user: User to update
        :param first_name: New first name (optional)
        :param last_name: New last name (optional)
        :param assistant_objection: New objection flag; ``False`` clears it (optional)
        :return: Updated User instance
        """
        if first_name is not None:
            user.first_name = first_name
        if last_name is not None:
            user.last_name = last_name
        if assistant_objection is not None:
            user.assistant_objection = assistant_objection

        saved = self._save_and_refresh(user)
        self._invalidate_cache(saved.id)
        return saved

    def verify_current_password(self, user: User, current_password: str) -> None:
        """Check a password against the stored hash without writing anything.

        Split out of :meth:`change_password` so a caller can place its own side effects
        between the check and the write. The password-change route revokes existing
        sessions in that gap, which must not happen when the check fails.

        :param user: User whose password to verify
        :param current_password: Password to compare against the stored hash
        :raises CurrentPasswordIncorrectError: If current password is incorrect
        """
        if not verify_password(current_password, user.hashed_password):
            raise CurrentPasswordIncorrectError("Current password is incorrect")

    def set_password(self, user: User, new_password: str) -> User:
        """Store a new password hash without verifying the previous one.

        :param user: User to update
        :param new_password: New password
        :return: Updated User instance
        """
        user.hashed_password = hash_password(new_password)
        saved = self._save_and_refresh(user)
        self._invalidate_cache(saved.id)
        return saved

    def change_password(self, user: User, current_password: str, new_password: str) -> User:
        """Change user password.

        :param user: User to update
        :param current_password: Current password for verification
        :param new_password: New password
        :return: Updated User instance
        :raises CurrentPasswordIncorrectError: If current password is incorrect
        """
        self.verify_current_password(user, current_password)
        return self.set_password(user, new_password)

    def delete_user(
        self, user: User, calculation_service: CalculationService | None = None
    ) -> str | None:
        """Delete user account.

        The user's opinions go with the account (FK cascade). When a calculation service is
        given, the result of every project that lost an opinion is recalculated in the same
        transaction, so a failure leaves both the account and the results untouched. Those
        projects are locked in id order before the account is deleted, so two concurrent
        deletions lock shared projects in the same order, and a project deletion, which locks
        its project first, cannot deadlock with this one. A project deleted in the meantime
        cannot be locked and is left out, so the account deletion goes through.

        The account's row is then locked and read again, so a photo change under way commits
        first and its key is the one returned. A row that is already gone ends the call.

        :param user: User to delete; only its id is read, so it may be detached
        :param calculation_service: Recalculates results of projects that lose an opinion
        :return: Photo key the row held when it was removed, or None when it held none or
            was already gone
        """
        user_id = user.id
        project_ids: list[UUID] = []
        if calculation_service is not None:
            statement = (
                select(ExpertOpinion.project_id).where(ExpertOpinion.user_id == user_id).distinct()
            )
            project_ids = [
                project_id
                for project_id in sorted(self._session.exec(statement).all())
                if calculation_service.lock_project(project_id)
            ]

        row = self._lock_user(user_id, key_share=False)
        if row is None:
            self._session.rollback()
            return None
        photo_key = row.photo_url

        self._session.delete(row)
        self._session.flush()
        if calculation_service is not None:
            for project_id in project_ids:
                calculation_service.stage_recalculation(project_id)
        self._session.commit()
        self._invalidate_cache(user_id)
        logger.info(
            "User deleted",
            extra={"event": "user_deleted", "user_id": str(user_id)},
        )
        return photo_key

    def _commit_went_through(
        self,
        user_id: UUID,
        photo_key: str | None,
        previous_key: str | None,
        commit_error: SQLAlchemyError,
    ) -> bool:
        """Say whether the row shows the change of a failed commit (a gone row: a removal does).

        The row is read under the lock, because the server can still be applying a commit
        whose connection was lost: an unlocked read would show the old key.

        :raises PhotoKeyUnconfirmedError: If the database cannot answer
        """
        try:
            self._session.close()
            row = self._lock_user(user_id, key_share=True)
            written = (row.photo_url if row else None) == photo_key
            self._session.close()
        except SQLAlchemyError:
            logger.exception(
                "Photo key could not be confirmed",
                extra={
                    "event": "photo_key_unconfirmed",
                    "user_id": str(user_id),
                    "key": photo_key,
                    "previous_key": previous_key,
                },
            )
            raise PhotoKeyUnconfirmedError from commit_error
        if written:
            logger.warning(
                "Photo key was written although the commit raised",
                extra={"event": "photo_key_commit_doubtful", "user_id": str(user_id)},
                exc_info=commit_error,
            )
        return written

    def replace_photo_key(
        self, user_id: UUID, photo_key: str | None, *, expected_keys: Collection[str] | None = None
    ) -> PhotoReplacement | None:
        """Put a new photo key on the account and say which key it replaced.

        The row is locked and read again first, so two requests of one account take turns.
        The caller deletes ``previous_key``, the key that was really replaced: the one the
        request saw at its start is stale if another upload or removal committed while this
        one waited for the storage. The returned user is detached before the commit, so it
        stays readable whatever happens to the row afterwards.

        A commit can go through and still raise, so after such an error the row is read back:
        the change counts as made when the row shows it.

        :param user_id: User UUID
        :param photo_key: New storage object key, or None to remove the photo
        :param expected_keys: For a caller that replaces particular photos: the change is made
            only while the row holds one of these keys
        :return: The account and the replaced key, or None when the account no longer exists or
            holds a key that is not in ``expected_keys``
        :raises SQLAlchemyError: If the change was not made
        :raises PhotoKeyUnconfirmedError: If the commit raised and the row cannot be read
        """
        # NO KEY UPDATE, so that inserts which reference the user are not blocked.
        user = self._lock_user(user_id, key_share=True)
        if user is None or (expected_keys is not None and user.photo_url not in expected_keys):
            self._session.rollback()
            return None
        previous_key = user.photo_url
        user.photo_url = photo_key
        self._session.flush()
        self._session.expunge(user)
        try:
            self._session.commit()
        except SQLAlchemyError as error:
            if not self._commit_went_through(user_id, photo_key, previous_key, error):
                raise
        finally:
            self._invalidate_cache(user_id)
        return PhotoReplacement(user=user, previous_key=previous_key)
