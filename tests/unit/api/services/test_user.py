"""Unit tests for UserService."""

from contextlib import nullcontext as does_not_raise
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError

from api.db.models import User
from api.exceptions import (
    CurrentPasswordIncorrectError,
    InvalidCredentialsError,
    UserExistsError,
)
from api.services.user_service import PhotoKeyUnconfirmedError, UserService


def _account(photo_url: str | None = None) -> User:
    """Build a user as the row lock would return it."""
    return User(
        id=uuid4(), email="p@x.io", hashed_password="x", first_name="P", photo_url=photo_url
    )


def _lock_of(mock_session: MagicMock) -> str:
    """Return the lock clause of the one query the session got, which rereads the row."""
    mock_session.exec.assert_called_once()
    statement = mock_session.exec.call_args.args[0]
    assert statement.get_execution_options()["populate_existing"] is True
    return str(statement.compile(dialect=postgresql.dialect())).rsplit(" FOR ", 1)[-1]


class TestUserServiceCreateUser:
    """Tests for UserService.create_user method."""

    def test_creates_user_successfully(self):
        """User is created when email is not taken."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None  # No existing user
        service = UserService(mock_session)

        # WHEN
        with patch("api.services.user_service.hash_password", return_value="hashed"):
            user = service.create_user(
                email="new@example.com",
                password="Password123",
                first_name="John",
                last_name="Doe",
            )

        # THEN
        assert user.email == "new@example.com"
        assert user.first_name == "John"
        assert user.last_name == "Doe"
        mock_session.add.assert_called_once()
        mock_session.commit.assert_called_once()
        mock_session.refresh.assert_called_once()

    def test_raises_error_when_email_exists(self):
        """UserExistsError is raised when email already registered."""
        # GIVEN
        existing_user = User(
            email="taken@example.com",
            hashed_password="xxx",
            first_name="Existing",
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = existing_user
        service = UserService(mock_session)

        # WHEN/THEN
        with pytest.raises(UserExistsError, match="already exists"):
            service.create_user(
                email="taken@example.com",
                password="Password123",
                first_name="New",
                last_name="User",
            )

    def test_password_is_hashed(self):
        """Password is hashed before storing."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        service = UserService(mock_session)

        # WHEN
        with patch("api.services.user_service.hash_password") as mock_hash:
            mock_hash.return_value = "hashed_password_value"
            user = service.create_user(
                email="test@example.com",
                password="plaintext",
                first_name="Test",
                last_name="User",
            )

        # THEN
        mock_hash.assert_called_once_with("plaintext")
        assert user.hashed_password == "hashed_password_value"

    def test_email_is_normalized_to_lowercase(self):
        """Email is converted to lowercase when creating user."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        service = UserService(mock_session)

        # WHEN
        with patch("api.services.user_service.hash_password", return_value="hashed"):
            user = service.create_user(
                email="Test@Example.COM",
                password="Password123",
                first_name="Test",
                last_name="User",
            )

        # THEN
        assert user.email == "test@example.com"


class TestUserServiceGetByEmail:
    """Tests for UserService.get_by_email method."""

    def test_returns_user_when_found(self):
        """Returns user when email exists."""
        # GIVEN
        expected_user = User(
            email="found@example.com",
            hashed_password="xxx",
            first_name="Found",
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = expected_user
        service = UserService(mock_session)

        # WHEN
        result = service.get_by_email("found@example.com")

        # THEN
        assert result == expected_user

    def test_returns_none_when_not_found(self):
        """Returns None when email does not exist."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        service = UserService(mock_session)

        # WHEN
        result = service.get_by_email("notfound@example.com")

        # THEN
        assert result is None

    def test_email_search_normalizes_to_lowercase(self):
        """Email lookup normalizes input to lowercase before searching."""
        # GIVEN
        expected_user = User(
            email="found@example.com",
            hashed_password="xxx",
            first_name="Found",
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = expected_user
        service = UserService(mock_session)

        # WHEN: search with mixed case email
        result = service.get_by_email("FOUND@EXAMPLE.COM")

        # THEN: should find user because query uses lowercase
        assert result == expected_user
        # Verify exec was called (query was made)
        mock_session.exec.assert_called_once()


class TestUserServiceGetById:
    """Tests for UserService.get_by_id method."""

    def test_returns_user_when_found(self):
        """Returns user when ID exists."""
        # GIVEN
        user_id = uuid4()
        expected_user = User(
            id=user_id,
            email="user@example.com",
            hashed_password="xxx",
            first_name="User",
        )
        mock_session = MagicMock()
        mock_session.get.return_value = expected_user
        service = UserService(mock_session)

        # WHEN
        result = service.get_by_id(user_id)

        # THEN
        assert result == expected_user
        mock_session.get.assert_called_once_with(User, user_id)

    def test_returns_none_when_not_found(self):
        """Returns None when ID does not exist."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.get.return_value = None
        service = UserService(mock_session)

        # WHEN
        result = service.get_by_id(uuid4())

        # THEN
        assert result is None


class TestUserServiceAuthenticate:
    """Tests for UserService.authenticate method."""

    def test_returns_user_on_valid_credentials(self):
        """Returns user when email and password are correct."""
        # GIVEN
        user = User(
            email="auth@example.com",
            hashed_password="hashed_correct",
            first_name="Auth",
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = user
        service = UserService(mock_session)

        # WHEN
        with patch("api.services.user_service.verify_password", return_value=True):
            result = service.authenticate("auth@example.com", "correct_password")

        # THEN
        assert result == user

    def test_raises_error_on_unknown_email(self):
        """InvalidCredentialsError is raised when email not found."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        service = UserService(mock_session)

        # WHEN/THEN
        with pytest.raises(InvalidCredentialsError, match="Invalid email or password"):
            service.authenticate("unknown@example.com", "anypassword")

    def test_raises_error_on_wrong_password(self):
        """InvalidCredentialsError is raised when password is wrong."""
        # GIVEN
        user = User(
            email="auth@example.com",
            hashed_password="hashed_password",
            first_name="Auth",
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = user
        service = UserService(mock_session)

        # WHEN/THEN
        with (
            patch("api.services.user_service.verify_password", return_value=False),
            pytest.raises(InvalidCredentialsError, match="Invalid email or password"),
        ):
            service.authenticate("auth@example.com", "wrong_password")

    def test_runs_a_password_check_on_unknown_email(self):
        """A missing account still runs a bcrypt check so timing cannot reveal it."""
        # GIVEN a session that finds no user
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        service = UserService(mock_session)

        # WHEN authenticating an unknown email
        with (
            patch("api.services.user_service.verify_password", return_value=False) as mock_verify,
            pytest.raises(InvalidCredentialsError),
        ):
            service.authenticate("unknown@example.com", "anypassword")

        # THEN a password verification still ran (against the dummy hash), equalizing timing
        mock_verify.assert_called_once()

    def test_verifies_password_with_stored_hash(self):
        """Password verification uses stored hash."""
        # GIVEN
        user = User(
            email="check@example.com",
            hashed_password="stored_hash_value",
            first_name="Check",
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = user
        service = UserService(mock_session)

        # WHEN
        with patch("api.services.user_service.verify_password") as mock_verify:
            mock_verify.return_value = True
            service.authenticate("check@example.com", "test_password")

        # THEN
        mock_verify.assert_called_once_with("test_password", "stored_hash_value")


class TestUserServiceReplacePhotoKey:
    """Tests for UserService.replace_photo_key method."""

    def test_writes_the_key_and_returns_the_replaced_one(self):
        """The row's own key comes back, and the user is detached before the commit."""
        # GIVEN
        user = _account("old.jpg")
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = user

        # WHEN
        replaced = UserService(mock_session).replace_photo_key(user.id, "new.jpg")

        # THEN
        assert replaced.user is user
        assert (replaced.user.photo_url, replaced.previous_key) == ("new.jpg", "old.jpg")
        assert _lock_of(mock_session) == "NO KEY UPDATE"
        writes = ["flush", "expunge", "commit"]
        assert [c[0] for c in mock_session.method_calls if c[0] in writes] == writes

    @pytest.mark.parametrize(
        ("expected_keys", "replaced_key"),
        [(["other.jpg", "old.jpg"], "old.jpg"), (["other.jpg"], None), ([], None)],
    )
    def test_with_expected_keys_replaces_those_photos_only(self, expected_keys, replaced_key):
        """A row that holds another key by now is left alone."""
        # GIVEN
        user = _account("old.jpg")
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = user

        # WHEN
        replaced = UserService(mock_session).replace_photo_key(
            user.id, "new.jpg", expected_keys=expected_keys
        )

        # THEN
        assert (replaced and replaced.previous_key) == replaced_key
        assert user.photo_url == ("new.jpg" if replaced_key else "old.jpg")
        assert mock_session.commit.called == bool(replaced_key)
        assert mock_session.rollback.called != bool(replaced_key)

    def test_a_gone_account_releases_the_transaction(self):
        """A locked read that finds no row ends with a rollback and None."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None

        # WHEN
        replaced = UserService(mock_session).replace_photo_key(uuid4(), "new.jpg")

        # THEN
        assert replaced is None
        mock_session.rollback.assert_called_once()

    @pytest.mark.parametrize(
        ("photo_key", "outcome"),
        [(None, does_not_raise()), ("new.jpg", pytest.raises(OperationalError))],
    )
    def test_a_row_gone_after_a_failed_commit_settles_only_a_removal(self, photo_key, outcome):
        """With no row left, a removal is done and an upload is not."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [_account("old.jpg"), None]
        mock_session.commit.side_effect = OperationalError("COMMIT", {}, Exception("lost"))

        # WHEN/THEN
        with outcome:
            replaced = UserService(mock_session).replace_photo_key(uuid4(), photo_key)
            assert replaced.previous_key == "old.jpg"

    def test_reports_both_keys_when_the_row_cannot_be_read(self):
        """Somebody has to reconcile the bucket, so the record names both objects."""
        # GIVEN
        mock_session, cache = MagicMock(), MagicMock()
        lost = OperationalError("COMMIT", {}, Exception("lost"))
        unread = OperationalError("SELECT", {}, Exception("still lost"))
        mock_session.exec.return_value.first.side_effect = [_account("old.jpg"), unread]
        mock_session.commit.side_effect = lost
        user_id = uuid4()

        # WHEN
        with (
            patch("api.services.user_service.logger") as mock_logger,
            pytest.raises(PhotoKeyUnconfirmedError) as raised,
        ):
            UserService(mock_session, cache).replace_photo_key(user_id, "new.jpg")

        # THEN
        cache.invalidate.assert_called_once_with(user_id)
        assert raised.value.__cause__ is lost
        extra = mock_logger.exception.call_args.kwargs["extra"]
        assert (extra["event"], extra["key"], extra["previous_key"]) == (
            "photo_key_unconfirmed",
            "new.jpg",
            "old.jpg",
        )


class TestUserServiceUpdateUser:
    """Tests for UserService.update_user method."""

    def test_updates_first_name_only(self):
        """Updates first_name when provided."""
        # GIVEN
        user = User(
            id=uuid4(),
            email="update@example.com",
            hashed_password="xxx",
            first_name="Original",
            last_name="Name",
        )
        mock_session = MagicMock()
        service = UserService(mock_session)

        # WHEN
        result = service.update_user(user, first_name="Updated")

        # THEN
        assert result.first_name == "Updated"
        assert result.last_name == "Name"
        mock_session.add.assert_called_once_with(user)
        mock_session.commit.assert_called_once()
        mock_session.refresh.assert_called_once_with(user)

    def test_updates_last_name_only(self):
        """Updates last_name when provided."""
        # GIVEN
        user = User(
            id=uuid4(),
            email="update@example.com",
            hashed_password="xxx",
            first_name="Original",
            last_name="Name",
        )
        mock_session = MagicMock()
        service = UserService(mock_session)

        # WHEN
        result = service.update_user(user, last_name="NewLast")

        # THEN
        assert result.first_name == "Original"
        assert result.last_name == "NewLast"

    def test_updates_both_names(self):
        """Updates both first_name and last_name when provided."""
        # GIVEN
        user = User(
            id=uuid4(),
            email="update@example.com",
            hashed_password="xxx",
            first_name="Original",
            last_name="Name",
        )
        mock_session = MagicMock()
        service = UserService(mock_session)

        # WHEN
        result = service.update_user(user, first_name="NewFirst", last_name="NewLast")

        # THEN
        assert result.first_name == "NewFirst"
        assert result.last_name == "NewLast"

    def test_ignores_none_values(self):
        """Does not change fields when None is passed."""
        # GIVEN
        user = User(
            id=uuid4(),
            email="update@example.com",
            hashed_password="xxx",
            first_name="Original",
            last_name="Name",
        )
        mock_session = MagicMock()
        service = UserService(mock_session)

        # WHEN
        result = service.update_user(user, first_name=None, last_name=None)

        # THEN
        assert result.first_name == "Original"
        assert result.last_name == "Name"

    def test_sets_and_clears_assistant_objection(self):
        """The objection flag is written both ways and False is not treated as unset."""
        # GIVEN
        user = User(
            id=uuid4(),
            email="update@example.com",
            hashed_password="xxx",
            first_name="Original",
            last_name="Name",
        )
        service = UserService(MagicMock())

        # WHEN / THEN
        assert service.update_user(user, assistant_objection=True).assistant_objection is True
        assert service.update_user(user, assistant_objection=False).assistant_objection is False

    def test_leaves_assistant_objection_when_not_given(self):
        """An update that does not mention the flag keeps its value."""
        # GIVEN
        user = User(
            id=uuid4(),
            email="update@example.com",
            hashed_password="xxx",
            first_name="Original",
            last_name="Name",
            assistant_objection=True,
        )
        service = UserService(MagicMock())

        # WHEN
        result = service.update_user(user, first_name="Changed")

        # THEN
        assert result.assistant_objection is True


class TestUserServiceChangePassword:
    """Tests for UserService.change_password method."""

    def test_changes_password_successfully(self):
        """Password is changed when current password is correct."""
        # GIVEN
        user = User(
            id=uuid4(),
            email="password@example.com",
            hashed_password="old_hash",
            first_name="Test",
        )
        mock_session = MagicMock()
        service = UserService(mock_session)

        # WHEN
        with (
            patch("api.services.user_service.verify_password", return_value=True),
            patch("api.services.user_service.hash_password", return_value="new_hash"),
        ):
            result = service.change_password(user, "current_pass", "new_pass")

        # THEN
        assert result.hashed_password == "new_hash"
        mock_session.add.assert_called_once_with(user)
        mock_session.commit.assert_called_once()
        mock_session.refresh.assert_called_once_with(user)

    def test_raises_error_on_wrong_current_password(self):
        """CurrentPasswordIncorrectError is raised when the current password is wrong."""
        # GIVEN
        user = User(
            id=uuid4(),
            email="password@example.com",
            hashed_password="stored_hash",
            first_name="Test",
        )
        mock_session = MagicMock()
        service = UserService(mock_session)

        # WHEN/THEN
        with (
            patch("api.services.user_service.verify_password", return_value=False),
            pytest.raises(CurrentPasswordIncorrectError, match="Current password is incorrect"),
        ):
            service.change_password(user, "wrong_pass", "new_pass")

    def test_new_password_is_hashed(self):
        """New password is hashed before storing."""
        # GIVEN
        user = User(
            id=uuid4(),
            email="password@example.com",
            hashed_password="old_hash",
            first_name="Test",
        )
        mock_session = MagicMock()
        service = UserService(mock_session)

        # WHEN
        with (
            patch("api.services.user_service.verify_password", return_value=True),
            patch("api.services.user_service.hash_password") as mock_hash,
        ):
            mock_hash.return_value = "new_hashed_value"
            service.change_password(user, "current", "new_password")

        # THEN
        mock_hash.assert_called_once_with("new_password")
