"""User business logic service."""

import logging
from uuid import UUID

from sqlalchemy.orm.exc import StaleDataError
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

        :param user_id: ID of the user whose cached snapshot should be dropped.
        """
        if self._user_cache is not None:
            self._user_cache.invalidate(user_id)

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

        :param email: User email
        :param password: Plain text password
        :return: Authenticated User
        :raises InvalidCredentialsError: If email not found or password incorrect
        """
        user = self.get_by_email(email)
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
    ) -> None:
        """Delete user account.

        The user's opinions go with the account (FK cascade). When a calculation service is
        given, the result of every project that lost an opinion is recalculated in the same
        transaction, so a failure leaves both the account and the results untouched. Those
        projects are locked in id order before the account is deleted, so two concurrent
        deletions lock shared projects in the same order, and a project deletion, which locks
        its project first, cannot deadlock with this one. A project deleted in the meantime
        cannot be locked and is left out, so the account deletion goes through.

        :param user: User to delete
        :param calculation_service: Recalculates results of projects that lose an opinion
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

        self._session.delete(user)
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

    def update_photo_url(self, user: User, photo_key: str | None) -> User | None:
        """Update the user's stored profile photo key.

        The account can be deleted while the caller waits for the storage. The update then
        matches no row and the session is rolled back, which expires ``user``. The cache is
        left alone, because ``delete_user`` has already dropped the entry.

        :param user: User to update
        :param photo_key: New storage object key, or None to remove the photo
        :return: Updated User instance, or None when the account no longer exists
        """
        user.photo_url = photo_key
        try:
            saved = self._save_and_refresh(user)
        except StaleDataError:
            self._session.rollback()
            return None
        self._invalidate_cache(saved.id)
        return saved
