"""Unit tests for AccountDeletionService."""

from contextlib import nullcontext
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError

from api.db.models import MemberRole, Project, ProjectMember, User
from api.exceptions import AccountHasOwnedProjectsError, InvalidProjectDispositionError
from api.schemas.auth import ProjectDisposition
from api.services.account_deletion_service import AccountDeletionService
from api.services.user_cache import UserCacheStore

_CALCULATION = "api.services.account_deletion_service.CalculationService"
_NO_DISPOSITION = "Provide a disposition"
_NOT_ANOTHER = "another member"
_NOT_A_MEMBER = "must be a member"

LOST = OperationalError("COMMIT", {}, Exception("lost"))
USER_ID = UUID(int=100)
HEIR_ID = UUID(int=101)
# A set of these iterates the last one first, so only a sort puts them in id order.
FIRST, SECOND, THIRD = UUID(int=1), UUID(int=2), UUID(int=8)


def _account(photo_url: str | None = None) -> User:
    """Build the account's row as the lock would return it."""
    return User(
        id=USER_ID, email="p@x.io", hashed_password="x", first_name="P", photo_url=photo_url
    )


def _project(project_id: UUID, admin_id: UUID) -> Project:
    return Project(id=project_id, name="P", admin_id=admin_id, scale_min=0, scale_max=10)


def _member(project_id: UUID, user_id: UUID, role: MemberRole) -> ProjectMember:
    return ProjectMember(project_id=project_id, user_id=user_id, role=role)


def _session(
    *, related: list[set[UUID]], rows: list[object], opinions: tuple[UUID, ...] = ()
) -> MagicMock:
    """A session that answers the reads of one deletion in their order.

    :param related: What each reading of the account's projects finds
    :param rows: What each single-row query finds: the project locks in id order, the
        account's row, then the memberships that the transfers need
    :param opinions: Projects with an opinion of the account
    """
    session = MagicMock()
    session.scalars.return_value.all.side_effect = [*related, list(opinions)]
    session.exec.return_value.first.side_effect = rows
    session.get.return_value = User(
        id=HEIR_ID, email="h@x.io", hashed_password="x", first_name="H", is_demo=False
    )
    return session


def _locks(session: MagicMock) -> list[tuple[str, UUID, str]]:
    """List the row locks the session was asked for, as table, row id and lock clause."""
    locks = []
    for call in session.exec.call_args_list:
        compiled = call.args[0].compile(dialect=postgresql.dialect())
        sql, clause = str(compiled), str(compiled).rsplit(" FOR ", 1)[-1]
        if " FOR " in sql:
            table = "users" if "FROM users" in sql else "projects"
            locks.append((table, compiled.params["id_1"], clause))
    return locks


class TestDeletion:
    """What a deletion that goes through does to the database."""

    @pytest.mark.parametrize("photo_url", [None, "profiles/u/photo.jpg"])
    def test_deletes_the_account_and_returns_the_key_the_locked_row_held(self, photo_url):
        """
        GIVEN an account without projects, with a photo or without one
        WHEN it is deleted
        THEN the row is locked FOR UPDATE and deleted in one commit, and its key comes back
        """
        # GIVEN
        row = _account(photo_url)
        session = _session(related=[set(), set()], rows=[row])

        # WHEN
        photo_key = AccountDeletionService(session).delete(USER_ID, [])

        # THEN
        assert photo_key == photo_url
        assert _locks(session) == [("users", USER_ID, "UPDATE")]
        assert session.exec.call_args.args[0].get_execution_options()["populate_existing"] is True
        session.delete.assert_called_once_with(row)
        session.commit.assert_called_once()

    def test_leaves_an_account_that_is_already_gone(self):
        """
        GIVEN an account whose row is gone by the time it is locked
        WHEN it is deleted
        THEN nothing is written and nothing raises
        """
        # GIVEN
        session = _session(related=[set()], rows=[None])

        # WHEN
        photo_key = AccountDeletionService(session).delete(USER_ID, [])

        # THEN
        assert photo_key is None
        session.rollback.assert_called_once()
        session.delete.assert_not_called()
        session.commit.assert_not_called()

    def test_locks_the_projects_in_id_order_and_then_the_account(self):
        """
        GIVEN an account with two projects of its own and one of another admin
        WHEN it is deleted with one of them handed over and one removed
        THEN each project is locked by itself in id order, the removed one FOR UPDATE and
            the others FOR NO KEY UPDATE, and the account's row after them
        """
        # GIVEN
        session = _session(
            related=[{THIRD, FIRST, SECOND}, {FIRST, SECOND, THIRD}],
            rows=[
                _project(FIRST, USER_ID),
                _project(SECOND, USER_ID),
                _project(THIRD, HEIR_ID),
                _account(),
                _member(FIRST, HEIR_ID, MemberRole.EXPERT),
                _member(FIRST, USER_ID, MemberRole.ADMIN),
            ],
        )
        dispositions = [
            ProjectDisposition(project_id=SECOND, action="delete"),
            ProjectDisposition(project_id=FIRST, action="transfer", new_admin_id=HEIR_ID),
        ]

        # WHEN
        AccountDeletionService(session).delete(USER_ID, dispositions)

        # THEN
        assert _locks(session) == [
            ("projects", FIRST, "NO KEY UPDATE"),
            ("projects", SECOND, "UPDATE"),
            ("projects", THIRD, "NO KEY UPDATE"),
            ("users", USER_ID, "UPDATE"),
        ]
        # A row the session already holds is read again, as it is under the lock.
        assert [
            call.args[0].get_execution_options().get("populate_existing")
            for call in session.exec.call_args_list[:4]
        ] == [True] * 4
        session.commit.assert_called_once()

    def test_a_project_that_joins_the_list_starts_the_locks_again(self):
        """
        GIVEN a second project that reaches the account while the first is being locked
        WHEN the account is deleted
        THEN the locks are given up and both projects are locked in id order
        """
        # GIVEN
        first, second = _project(FIRST, HEIR_ID), _project(SECOND, HEIR_ID)
        session = _session(
            related=[{SECOND}, {FIRST, SECOND}, {FIRST, SECOND}, {FIRST, SECOND}],
            rows=[second, _account(), first, second, _account()],
        )

        # WHEN
        AccountDeletionService(session).delete(USER_ID, [])

        # THEN
        session.rollback.assert_called_once()
        assert [(table, row_id) for table, row_id, _ in _locks(session)] == [
            ("projects", SECOND),
            ("users", USER_ID),
            ("projects", FIRST),
            ("projects", SECOND),
            ("users", USER_ID),
        ]
        session.commit.assert_called_once()

    def test_recalculates_each_project_that_lost_an_opinion(self):
        """
        GIVEN an account with opinions in three projects
        WHEN it is deleted
        THEN each is recalculated in id order inside the transaction that deletes it
        """
        # GIVEN
        ids = (FIRST, SECOND, THIRD)
        session = _session(
            related=[set(ids), set(ids)],
            rows=[*(_project(i, HEIR_ID) for i in ids), _account()],
            opinions=(THIRD, FIRST, SECOND),
        )

        # WHEN
        with patch(_CALCULATION) as calculation_class:
            AccountDeletionService(session).delete(USER_ID, [])

        # THEN
        calculation = calculation_class.return_value
        assert [c.args[0] for c in calculation.stage_recalculation.call_args_list] == list(ids)
        calculation.recalculate.assert_not_called()
        session.commit.assert_called_once()

    def test_recalculates_neither_a_removed_project_nor_one_without_an_opinion(self):
        """
        GIVEN an account with an opinion in a project it removes, and none in another one
        WHEN it is deleted
        THEN neither is recalculated
        """
        # GIVEN
        session = _session(
            related=[{FIRST, SECOND}, {FIRST, SECOND}],
            rows=[_project(FIRST, USER_ID), _project(SECOND, HEIR_ID), _account()],
            opinions=(FIRST,),
        )

        # WHEN
        with patch(_CALCULATION) as calculation_class:
            AccountDeletionService(session).delete(
                USER_ID, [ProjectDisposition(project_id=FIRST, action="delete")]
            )

        # THEN
        calculation_class.return_value.stage_recalculation.assert_not_called()

    def test_skips_a_project_deleted_before_it_could_be_locked(self):
        """
        GIVEN a project of the account's list that is gone when its lock is asked for
        WHEN the account is deleted
        THEN the other project is recalculated and the account is deleted
        """
        # GIVEN
        session = _session(
            related=[{FIRST, SECOND}, {FIRST}],
            rows=[_project(FIRST, HEIR_ID), None, _account()],
            opinions=(FIRST,),
        )

        # WHEN
        with patch(_CALCULATION) as calculation_class:
            AccountDeletionService(session).delete(USER_ID, [])

        # THEN
        calculation = calculation_class.return_value
        assert [c.args[0] for c in calculation.stage_recalculation.call_args_list] == [FIRST]
        session.rollback.assert_not_called()
        session.commit.assert_called_once()

    def test_recalculates_after_the_account_is_flushed_out(self):
        """
        GIVEN an account with an opinion
        WHEN it is deleted
        THEN the cascade is flushed before the recalculation, and the commit comes last
        """
        # GIVEN
        session = _session(
            related=[{FIRST}, {FIRST}],
            rows=[_project(FIRST, HEIR_ID), _account()],
            opinions=(FIRST,),
        )
        calls = MagicMock()
        calls.attach_mock(session, "session")

        # WHEN
        with patch(_CALCULATION) as calculation_class:
            calls.attach_mock(calculation_class.return_value, "calculation")
            AccountDeletionService(session).delete(USER_ID, [])

        # THEN
        expected = [
            "session.delete",
            "session.flush",
            "calculation.stage_recalculation",
            "session.commit",
        ]
        assert [c[0] for c in calls.mock_calls if c[0] in expected] == expected

    @pytest.mark.parametrize("failing", ["lock", "recalculation", "flush"])
    def test_a_failure_before_the_commit_rolls_back(self, failing):
        """
        GIVEN a lock, a recalculation or a flush that fails
        WHEN the account is deleted
        THEN the error comes out with the transaction rolled back and nothing committed
        """
        # GIVEN
        session = _session(
            related=[{FIRST}, {FIRST}],
            rows=[_project(FIRST, HEIR_ID), _account()],
            opinions=(FIRST,),
        )
        if failing == "flush":
            session.flush.side_effect = RuntimeError("boom")
        if failing == "lock":
            session.exec.side_effect = RuntimeError("boom")

        # WHEN / THEN
        with patch(_CALCULATION) as calculation_class:
            if failing == "recalculation":
                stage = calculation_class.return_value.stage_recalculation
                stage.side_effect = RuntimeError("boom")
            with pytest.raises(RuntimeError, match="boom"):
                AccountDeletionService(session).delete(USER_ID, [])
        session.rollback.assert_called_once()
        session.commit.assert_not_called()

    @pytest.mark.parametrize("gone", [True, False])
    def test_a_commit_that_raises_is_settled_by_the_row(self, gone):
        """
        GIVEN a commit whose answer is lost
        WHEN the account is deleted
        THEN the row is read again under a lock: a row that is gone makes the deletion go on,
            and one that is there lets the error out
        """
        # GIVEN
        session = _session(
            related=[set(), set()],
            rows=[_account("profiles/u/photo.jpg"), None if gone else USER_ID],
        )
        session.commit.side_effect = LOST
        cache = MagicMock()

        # WHEN
        with nullcontext() if gone else pytest.raises(OperationalError):
            photo_key = AccountDeletionService(session, cache).delete(USER_ID, [])
            assert photo_key == "profiles/u/photo.jpg"

        # THEN
        assert _locks(session) == [
            ("users", USER_ID, "UPDATE"),
            ("users", USER_ID, "NO KEY UPDATE"),
        ]
        assert cache.invalidate.called == gone

    def test_a_commit_that_cannot_be_settled_drops_the_cached_account(self):
        """
        GIVEN a commit whose answer is lost and a database that does not come back
        WHEN the account is deleted
        THEN the error of the commit comes out, the doubt is on record and no cached account
            is left to accept its tokens
        """
        # GIVEN
        unread = OperationalError("SELECT", {}, Exception("still lost"))
        session = _session(related=[set(), set()], rows=[_account(), unread])
        session.commit.side_effect = LOST
        cache = MagicMock()

        # WHEN
        with (
            patch("api.services.account_deletion_service.logger") as logger,
            pytest.raises(OperationalError) as raised,
        ):
            AccountDeletionService(session, cache).delete(USER_ID, [])

        # THEN
        assert raised.value is LOST
        assert logger.exception.call_args.kwargs["extra"] == {
            "event": "account_deletion_unconfirmed",
            "user_id": str(USER_ID),
        }
        logger.info.assert_not_called()
        cache.invalidate.assert_called_once_with(USER_ID)

    def test_gives_the_connection_back_before_the_cache_is_asked(self):
        """
        GIVEN a configured user cache
        WHEN the account is deleted
        THEN the commit comes first, then the connection goes back, then the entry is dropped
        """
        # GIVEN
        session = _session(related=[set(), set()], rows=[_account()])
        calls = MagicMock()
        calls.attach_mock(session, "session")
        cache = MagicMock(spec=UserCacheStore)
        calls.attach_mock(cache, "cache")

        # WHEN
        AccountDeletionService(session, cache).delete(USER_ID, [])

        # THEN
        expected = ["session.commit", "session.close", "cache.invalidate"]
        assert [c[0] for c in calls.mock_calls if c[0] in expected] == expected
        cache.invalidate.assert_called_once_with(USER_ID)


_OWNED = ProjectDisposition(project_id=FIRST, action="delete")


def _transfer_to(new_admin_id: UUID | None) -> ProjectDisposition:
    return ProjectDisposition(project_id=FIRST, action="transfer", new_admin_id=new_admin_id)


class TestRefusals:
    """A request that the locked rows do not bear out changes nothing."""

    @pytest.mark.parametrize(
        ("dispositions", "membership", "is_demo", "error", "message"),
        [
            pytest.param([], None, False, AccountHasOwnedProjectsError, _NO_DISPOSITION, id="none"),
            pytest.param(
                [_OWNED, _OWNED],
                None,
                False,
                AccountHasOwnedProjectsError,
                _NO_DISPOSITION,
                id="one project twice",
            ),
            pytest.param(
                [_OWNED, ProjectDisposition(project_id=uuid4(), action="delete")],
                None,
                False,
                AccountHasOwnedProjectsError,
                _NO_DISPOSITION,
                id="a project not owned",
            ),
            pytest.param(
                [_transfer_to(None)],
                None,
                False,
                InvalidProjectDispositionError,
                _NOT_ANOTHER,
                id="no new admin",
            ),
            pytest.param(
                [_transfer_to(USER_ID)],
                None,
                False,
                InvalidProjectDispositionError,
                _NOT_ANOTHER,
                id="the account itself",
            ),
            pytest.param(
                [_transfer_to(HEIR_ID)],
                None,
                False,
                InvalidProjectDispositionError,
                _NOT_A_MEMBER,
                id="no member",
            ),
            pytest.param(
                [_transfer_to(HEIR_ID)],
                _member(FIRST, HEIR_ID, MemberRole.EXPERT),
                True,
                InvalidProjectDispositionError,
                _NOT_A_MEMBER,
                id="a demo account",
            ),
        ],
    )
    def test_is_refused_and_rolled_back(self, dispositions, membership, is_demo, error, message):
        """
        GIVEN an account that owns one project
        WHEN the dispositions do not cover it, or name no other member as the new admin
        THEN the request is refused, and the transaction is rolled back with nothing written
        """
        # GIVEN
        session = _session(
            related=[{FIRST}, {FIRST}],
            rows=[_project(FIRST, USER_ID), _account(), membership],
        )
        session.get.return_value.is_demo = is_demo

        # WHEN / THEN
        with pytest.raises(error, match=message):
            AccountDeletionService(session).delete(USER_ID, dispositions)
        session.rollback.assert_called_once()
        session.add.assert_not_called()
        session.delete.assert_not_called()
        session.commit.assert_not_called()


class TestCheckDispositions:
    """The check that runs before anything is touched: no lock, no write, no connection kept."""

    def test_reads_the_owned_projects_without_a_lock_and_writes_nothing(self):
        """
        GIVEN dispositions that cover the owned projects
        WHEN they are checked
        THEN no row is locked or written, and the connection goes back to the pool
        """
        # GIVEN
        session = MagicMock()
        session.exec.return_value.all.return_value = [_project(FIRST, USER_ID)]
        session.exec.return_value.first.return_value = _member(FIRST, HEIR_ID, MemberRole.EXPERT)
        session.get.return_value = User(
            id=HEIR_ID, email="h@x.io", hashed_password="x", first_name="H", is_demo=False
        )

        # WHEN
        AccountDeletionService(session).check_dispositions(USER_ID, [_transfer_to(HEIR_ID)])

        # THEN
        assert _locks(session) == []
        session.close.assert_called_once()
        session.add.assert_not_called()
        session.delete.assert_not_called()
        session.flush.assert_not_called()
        session.commit.assert_not_called()

    @pytest.mark.parametrize(
        ("dispositions", "error", "message"),
        [
            pytest.param([], AccountHasOwnedProjectsError, _NO_DISPOSITION, id="none"),
            pytest.param(
                [_transfer_to(HEIR_ID)],
                InvalidProjectDispositionError,
                _NOT_A_MEMBER,
                id="no member",
            ),
        ],
    )
    def test_refuses_as_the_deletion_does_and_gives_the_connection_back(
        self, dispositions, error, message
    ):
        """
        GIVEN an account that owns one project
        WHEN the dispositions do not cover it, or name no member as the new admin
        THEN the refusal is the one of the deletion, and no connection stays out
        """
        # GIVEN
        session = MagicMock()
        session.exec.return_value.all.return_value = [_project(FIRST, USER_ID)]
        session.exec.return_value.first.return_value = None

        # WHEN / THEN
        with pytest.raises(error, match=message):
            AccountDeletionService(session).check_dispositions(USER_ID, dispositions)
        session.close.assert_called_once()
