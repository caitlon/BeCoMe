"""The order of the steps DELETE /users/me takes."""

from inspect import unwrap
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.exc import OperationalError

from api.auth.revocation_store import RevocationStoreError
from api.db.models import User
from api.exceptions import AccountHasOwnedProjectsError, CurrentPasswordIncorrectError
from api.routes.users import delete_current_user
from api.schemas.auth import DeleteAccountRequest
from api.services.storage.exceptions import StorageDeleteError, StorageError

_KEY = "profiles/u/photo.jpg"


def _account(photo_url: str | None = _KEY) -> User:
    return User(
        id=uuid4(), email="p@x.io", hashed_password="x", first_name="P", photo_url=photo_url
    )


def _delete(calls: MagicMock, user: User | None = None, *, storage_configured: bool = True) -> None:
    """Call the route without its limiter, its collaborators replaced by ``calls``."""
    users = MagicMock()
    users.replace_photo_key = calls.replace_photo_key
    users.release_connection = calls.release_connection
    users.verify_current_password = calls.verify_password
    with patch("api.routes.users.log_account_deletion", calls.log):
        unwrap(delete_current_user)(
            request=MagicMock(),
            current_user=user or _account(),
            data=DeleteAccountRequest(current_password="x"),
            service=users,
            deletion_service=calls.deletion,
            storage_service=calls.storage if storage_configured else None,
            store=calls.store,
            throttle=MagicMock(),
        )


def _steps(calls: MagicMock) -> list[str]:
    """The calls made, without the truth tests of the mocks."""
    return [name for name, _args, _kwargs in calls.mock_calls if not name.endswith("__bool__")]


class TestOrderOfTheSteps:
    """The stored files go before the account, the tokens after it."""

    def test_checks_then_clears_the_bucket_then_deletes_then_revokes(self):
        """
        GIVEN a deletion that goes through
        WHEN the route runs
        THEN it checks the dispositions, clears the bucket, deletes the account, logs that,
            removes the photo by the key it got back and revokes the tokens
        """
        # GIVEN
        calls = MagicMock()
        calls.deletion.delete.return_value = _KEY

        # WHEN
        _delete(calls)

        # THEN
        assert _steps(calls) == [
            "verify_password",
            "deletion.check_dispositions",
            "storage.delete_account",
            "deletion.delete",
            "log",
            "storage.delete",
            "store.set_user_valid_after",
        ]
        calls.storage.delete.assert_called_once_with(_KEY)

    def test_a_refusal_of_the_first_check_touches_neither_bucket_nor_database(self):
        """
        GIVEN dispositions that do not cover the owned projects
        WHEN the route runs
        THEN the refusal comes out before any object is removed or any row written
        """
        # GIVEN
        calls = MagicMock()
        calls.deletion.check_dispositions.side_effect = AccountHasOwnedProjectsError("owned")

        # WHEN / THEN
        with pytest.raises(AccountHasOwnedProjectsError):
            _delete(calls)
        assert _steps(calls) == ["verify_password", "deletion.check_dispositions"]

    def test_a_wrong_password_ends_the_request_before_the_first_check(self):
        """
        GIVEN a password that does not match
        WHEN the route runs
        THEN nothing is checked, removed or written
        """
        # GIVEN
        calls = MagicMock()
        calls.verify_password.side_effect = CurrentPasswordIncorrectError

        # WHEN / THEN
        with pytest.raises(CurrentPasswordIncorrectError):
            _delete(calls)
        assert _steps(calls) == ["verify_password"]

    def test_a_deletion_that_stops_after_the_bucket_leaves_no_file_without_an_account(self):
        """
        GIVEN a database that fails the deletion of an account without a photo, as a process
            that dies there would
        WHEN the route runs
        THEN the files are gone, the account is still there and no token is revoked
        """
        # GIVEN
        calls = MagicMock()
        calls.storage.delete_account.return_value = []
        calls.deletion.delete.side_effect = OperationalError("COMMIT", {}, Exception("gone"))

        # WHEN / THEN
        with pytest.raises(OperationalError):
            _delete(calls, _account(photo_url=None))
        assert _steps(calls) == [
            "verify_password",
            "deletion.check_dispositions",
            "storage.delete_account",
            "deletion.delete",
        ]

    def test_a_failing_revocation_comes_after_every_file_is_gone_and_the_record(self):
        """
        GIVEN a revocation store that fails
        WHEN the route runs
        THEN the failure reaches the caller, and by then the bucket is cleared and the
            deletion is on record
        """
        # GIVEN
        calls = MagicMock()
        calls.deletion.delete.return_value = _KEY
        calls.store.set_user_valid_after.side_effect = RevocationStoreError("down")

        # WHEN / THEN
        with pytest.raises(RevocationStoreError):
            _delete(calls)
        assert _steps(calls)[-4:] == [
            "deletion.delete",
            "log",
            "storage.delete",
            "store.set_user_valid_after",
        ]


_REFUSAL = AccountHasOwnedProjectsError("owned")
_FAILURE = OperationalError("COMMIT", {}, Exception("gone"))


class TestKeyOfARemovedPhoto:
    """An account that stays does not name a photo that was removed."""

    @pytest.mark.parametrize("error", [_REFUSAL, _FAILURE], ids=["a refusal", "a failure"])
    def test_is_taken_off_the_account_when_the_deletion_raises(self, error):
        """
        GIVEN a bucket that gave up two objects, and a transaction that refuses or fails
        WHEN the route runs
        THEN the account gives up a key that is one of them, whatever key it held at the
            start, the connection is given back and the error goes on
        """
        # GIVEN
        calls = MagicMock()
        calls.storage.delete_account.return_value = [_KEY, "profiles/u/new.jpg"]
        calls.deletion.delete.side_effect = error
        user = _account(photo_url=None)

        # WHEN
        with pytest.raises(type(error)) as raised:
            _delete(calls, user)

        # THEN
        assert raised.value is error
        assert _steps(calls)[-3:] == [
            "deletion.delete",
            "replace_photo_key",
            "release_connection",
        ]
        calls.replace_photo_key.assert_called_once_with(
            user.id, None, expected_keys=[_KEY, "profiles/u/new.jpg"]
        )

    @pytest.mark.parametrize(
        ("clean_up", "storage_configured"),
        [
            pytest.param(StorageError("list"), True, id="the listing failed"),
            pytest.param(StorageDeleteError("delete"), True, id="the removal failed"),
            pytest.param([[_KEY]], False, id="no storage configured"),
            pytest.param([[]], True, id="nothing to remove"),
        ],
    )
    def test_stays_as_it_is_unless_an_object_was_removed(self, clean_up, storage_configured):
        """
        GIVEN a bucket that was not cleared, or held nothing of the account
        WHEN the deletion raises
        THEN nothing is written
        """
        # GIVEN
        calls = MagicMock()
        calls.storage.delete_account.side_effect = clean_up
        calls.deletion.delete.side_effect = _REFUSAL

        # WHEN / THEN
        with pytest.raises(AccountHasOwnedProjectsError):
            _delete(calls, storage_configured=storage_configured)
        calls.replace_photo_key.assert_not_called()

    def test_a_failing_write_is_logged_and_the_first_error_goes_on(self):
        """
        GIVEN a database that also fails the write that clears the key
        WHEN the deletion raises
        THEN the caller gets the error of the deletion, the failure is logged with the user's
            id alone, and the connection is given back
        """
        # GIVEN
        calls = MagicMock()
        calls.storage.delete_account.return_value = [_KEY]
        calls.deletion.delete.side_effect = _REFUSAL
        calls.replace_photo_key.side_effect = OperationalError("UPDATE", {}, Exception("gone"))
        user = _account()

        # WHEN
        with (
            patch("api.routes.users.logger") as logger,
            pytest.raises(AccountHasOwnedProjectsError) as raised,
        ):
            _delete(calls, user)

        # THEN
        assert raised.value is _REFUSAL
        logger.warning.assert_called_once_with(
            "Photo key could not be cleared",
            exc_info=True,
            extra={"event": "photo_key_not_cleared", "user_id": str(user.id)},
        )
        assert _steps(calls)[-1] == "release_connection"
