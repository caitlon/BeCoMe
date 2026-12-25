"""The deletion of an account against other writers, on PostgreSQL.

The refusals go through the HTTP API, and the other writer commits through an engine of its own at
a chosen point of the deletion. The deadlock cases run the services in two threads.

Run with: uv run pytest tests/integration/api/db/test_account_deletion_postgres.py -v
"""

import shutil
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from typing import NamedTuple
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event
from sqlmodel import Session, select

from api.db.models import (
    CalculationResult,
    ExpertOpinion,
    Invitation,
    Project,
    ProjectMember,
    User,
)
from api.dependencies import get_storage_service
from api.exceptions import (
    AccountHasOwnedProjectsError,
    InvitationNotFoundError,
    MemberNotFoundError,
    OpinionNotFoundError,
    ProjectNotFoundError,
)
from api.schemas.auth import ProjectDisposition
from api.services.account_deletion_service import AccountDeletionService
from api.services.calculation_service import CalculationService
from api.services.invitation_service import InvitationService
from api.services.opinion_service import OpinionService
from api.services.project_membership_service import ProjectMembershipService
from api.services.project_service import ProjectService
from api.services.storage.base import StorageService
from tests.integration.api.conftest import (
    build_test_app,
    create_project,
    delete_account,
    join_project,
    register_and_login,
    submit_opinion,
)
from tests.shared.helpers import add_project

pytestmark = pytest.mark.skipif(
    not shutil.which("pg_ctl"),
    reason="PostgreSQL not installed (pg_ctl not found in PATH)",
)

_LOCKS = ("FOR UPDATE", "FOR NO KEY UPDATE")


class _Api(NamedTuple):
    """The app on PostgreSQL, the engine its requests use and the one other writers use."""

    client: TestClient
    requests: Engine
    others: Engine
    storage: MagicMock


def _engine(database) -> Engine:
    """An engine on which a lock that is waited for in vain fails a broken run, not hangs it."""
    info = database.info
    return create_engine(
        f"postgresql+psycopg2://{info.user}:@{info.host}:{info.port}/{info.dbname}",
        connect_args={"options": "-c lock_timeout=10s"},
    )


@pytest.fixture
def api(postgresql_with_schema) -> Iterator[_Api]:
    requests, others = _engine(postgresql_with_schema), _engine(postgresql_with_schema)
    storage = MagicMock(spec=StorageService)
    app = build_test_app(requests)
    app.dependency_overrides[get_storage_service] = lambda: storage
    with TestClient(app) as client:
        yield _Api(client, requests, others, storage)
    requests.dispose()
    others.dispose()


@contextmanager
def _before_the_first_row_lock(
    api: _Api, change: Callable[[Session], object]
) -> Iterator[list[Future[object]]]:
    """Run ``change`` in another thread when a request is about to lock its first row.

    The request waits until the change is over, two seconds at most.

    :return: A list that gets the future of the change once it has started.
    """
    started: list[Future[object]] = []

    def run() -> object:
        with Session(api.others) as session:
            return change(session)

    with ThreadPoolExecutor(max_workers=1) as pool:

        def at_lock(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
            if not started and any(lock in statement for lock in _LOCKS):
                started.append(pool.submit(run))
                wait(started, timeout=2)

        event.listen(api.requests, "before_cursor_execute", at_lock)
        try:
            yield started
        finally:
            event.remove(api.requests, "before_cursor_execute", at_lock)


def _user_id(api: _Api, email: str) -> UUID:
    with Session(api.others) as session:
        return session.exec(select(User.id).where(User.email == email)).one()


def _set_photo(api: _Api, user_id: UUID, key: str) -> None:
    with Session(api.others) as session:
        user = session.get(User, user_id)
        user.photo_url = key
        session.add(user)
        session.commit()


class TestRefusalAfterAnotherRequestChangedAProject:
    """A disposition that no longer holds when the projects are written."""

    @pytest.mark.parametrize(
        ("change", "expected_status", "expected_code", "second_admin"),
        [
            ("the heir leaves", 422, "invalid_project_disposition", "owner"),
            ("the project changes hands", 409, "account_has_owned_projects", "heir"),
        ],
    )
    def test_leaves_everything_as_it_was(
        self, api, change, expected_status, expected_code, second_admin
    ):
        """
        GIVEN an owner of two projects, one to transfer and one to transfer or delete
        WHEN another request changes the second one while the deletion runs
        THEN the deletion is refused with every project and the account as they were, after
            the bucket was asked once, before the transaction, to remove the account's files,
            and the account no longer names the removed photo
        """
        # GIVEN
        owner = register_and_login(api.client, "owner@example.com")
        first = create_project(api.client, owner, "First")["id"]
        second = create_project(api.client, owner, "Second")["id"]
        _, first_heir = join_project(api.client, owner, first, "first-heir@example.com")
        _, second_heir = join_project(api.client, owner, second, "second-heir@example.com")
        owner_id = _user_id(api, "owner@example.com")
        _set_photo(api, owner_id, "profiles/owner.jpg")
        api.storage.delete_account.return_value = ["profiles/owner.jpg"]
        dispositions = [
            {"project_id": first, "action": "transfer", "new_admin_id": first_heir},
            {"project_id": second, "action": "transfer", "new_admin_id": second_heir}
            if change == "the heir leaves"
            else {"project_id": second, "action": "delete"},
        ]

        def apply(session: Session) -> object:
            if change == "the heir leaves":
                return ProjectMembershipService(session).leave_project(
                    UUID(second), UUID(second_heir), CalculationService(session)
                )
            return ProjectService(session).transfer_ownership(
                UUID(second), UUID(second_heir), admin_id=owner_id
            )

        # WHEN
        with _before_the_first_row_lock(api, apply) as changed:
            response = delete_account(api.client, owner, dispositions)
        changed[0].result()

        # THEN
        admins = {"owner": owner_id, "heir": UUID(second_heir)}
        with Session(api.others) as check:
            account = check.get(User, owner_id)
            assert account is not None
            found = (
                response.status_code,
                response.json().get("code"),
                check.get(Project, UUID(first)).admin_id,
                check.get(Project, UUID(second)).admin_id,
                account.photo_url,
            )
        assert found == (expected_status, expected_code, owner_id, admins[second_admin], None)
        api.storage.delete_account.assert_called_once_with(owner_id)
        api.storage.delete.assert_not_called()


class TestOpinionSubmittedWhileTheAccountIsDeleted:
    """A first opinion in another project, committed after the deletion read its projects."""

    @pytest.mark.parametrize("others_have_an_opinion", [True, False])
    def test_the_result_counts_only_the_opinions_that_are_left(self, api, others_have_an_opinion):
        """
        GIVEN a member of another project who has given no opinion there yet
        WHEN the member submits one while the account is being deleted
        THEN the stored result counts only the opinions that are left, or is gone without any
        """
        # GIVEN
        admin = register_and_login(api.client, "admin@example.com")
        project = create_project(api.client, admin, "Other")["id"]
        member, member_id = join_project(api.client, admin, project, "member@example.com")
        if others_have_an_opinion:
            submit_opinion(api.client, admin, project, 10.0, 20.0, 30.0)

        def submit(session: Session) -> object:
            return OpinionService(session).upsert_opinion(
                UUID(project),
                UUID(member_id),
                "Expert",
                70.0,
                80.0,
                90.0,
                CalculationService(session),
            )

        # WHEN
        with _before_the_first_row_lock(api, submit) as submitted:
            response = delete_account(api.client, member)
        submitted[0].result()

        # THEN
        assert response.status_code == 204
        with Session(api.others) as check:
            counted = check.exec(
                select(CalculationResult.num_experts).where(
                    CalculationResult.project_id == UUID(project)
                )
            ).all()
        assert counted == ([1] if others_have_an_opinion else [])


# The account is a member of SHARED and OTHER, has an invitation to INVITING and none to QUIET.
SHARED, OTHER, INVITING, QUIET = (UUID(int=number) for number in (2, 3, 4, 5))


class _Seed(NamedTuple):
    """The accounts, the project the deletion removes and the pending invitation."""

    account: UUID
    admin: UUID
    colleague: UUID
    removed: UUID
    invitation: UUID


def _seed(engine: Engine, removed: UUID) -> _Seed:
    """Commit the projects of the deadlock cases, with their opinions and results."""
    with Session(engine) as session:
        account, admin, colleague = (
            User(email=f"{name}@example.com", hashed_password="x", first_name=name, last_name=name)
            for name in ("account", "admin", "colleague")
        )
        session.add_all([account, admin, colleague])
        session.flush()
        add_project(session, account, id=removed, name="Removed")
        for project_id in (SHARED, OTHER, INVITING, QUIET):
            add_project(session, admin, id=project_id, name=str(project_id))
        for project_id, member in [(removed, colleague), (SHARED, account), (OTHER, account)]:
            session.add(ProjectMember(project_id=project_id, user_id=member.id))
        for project_id in (SHARED, OTHER):
            session.add(ProjectMember(project_id=project_id, user_id=colleague.id))
        invitation = Invitation(
            id=uuid4(), project_id=INVITING, invitee_id=account.id, inviter_id=admin.id
        )
        session.add(invitation)
        for project_id, author in [
            (SHARED, account),
            (SHARED, admin),
            (SHARED, colleague),
            (OTHER, admin),
            (OTHER, colleague),
        ]:
            session.add(
                ExpertOpinion(
                    project_id=project_id,
                    user_id=author.id,
                    position="Expert",
                    lower_bound=10.0,
                    peak=20.0,
                    upper_bound=30.0,
                )
            )
        session.flush()
        for project_id in (SHARED, OTHER):
            CalculationService(session).stage_recalculation(project_id)
        session.commit()
        return _Seed(account.id, admin.id, colleague.id, removed, invitation.id)


_Write = Callable[[Session, _Seed], object]

_INVITING = "invitation sent"

_WRITERS: dict[str, _Write] = {
    "opinion submitted": lambda session, seed: OpinionService(session).upsert_opinion(
        OTHER, seed.account, "Expert", 70.0, 80.0, 90.0, CalculationService(session)
    ),
    "opinion deleted": lambda session, seed: OpinionService(session).delete_opinion(
        SHARED, seed.account, CalculationService(session)
    ),
    "project handed to the account": lambda session, seed: ProjectService(
        session
    ).transfer_ownership(SHARED, seed.account, admin_id=seed.admin),
    "account leaves": lambda session, seed: ProjectMembershipService(session).leave_project(
        SHARED, seed.account, CalculationService(session)
    ),
    "account removed": lambda session, seed: ProjectMembershipService(session).remove_member(
        SHARED, seed.account, CalculationService(session), admin_id=seed.admin
    ),
    "invitation accepted": lambda session, seed: InvitationService(session).accept_invitation(
        seed.invitation, seed.account
    ),
    _INVITING: lambda session, seed: InvitationService(session).invite_by_email(
        QUIET, seed.admin, "account@example.com"
    ),
    "second account deleted": lambda session, seed: AccountDeletionService(session).delete(
        seed.colleague, []
    ),
}

# What the writer is told when the deletion holds every lock before the writer starts.
_REFUSED_AFTER_THE_DELETION: dict[str, type[Exception]] = {
    "opinion submitted": ProjectNotFoundError,
    "opinion deleted": OpinionNotFoundError,
    "project handed to the account": MemberNotFoundError,
    "account leaves": MemberNotFoundError,
    "account removed": MemberNotFoundError,
    "invitation accepted": InvitationNotFoundError,
}


def _race(
    engine: Engine,
    seed: _Seed,
    write: _Write,
    holder: str,
    mark: tuple[str, ...],
) -> dict[str, BaseException]:
    """Run the deletion and ``write`` in two threads, ``holder`` going first.

    The holder stops after the first statement that has all of ``mark``, with what it locks
    held, and only then does the other thread start.

    :return: The error of each of the two that raised one, by its name
    """
    holding = threading.Event()

    def after_statement(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        first = threading.current_thread().name == holder and not holding.is_set()
        if first and all(part in statement for part in mark):
            holding.set()
            time.sleep(0.5)

    def run(name: str, action: Callable[[Session], object]) -> None:
        threading.current_thread().name = name
        if name != holder:
            assert holding.wait(timeout=10), "the first thread never got to its lock"
        with Session(engine) as session:
            action(session)

    dispositions = [ProjectDisposition(project_id=seed.removed, action="delete")]
    event.listen(engine, "after_cursor_execute", after_statement)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {
            "deletion": pool.submit(
                run,
                "deletion",
                lambda session: AccountDeletionService(session).delete(seed.account, dispositions),
            ),
            "writer": pool.submit(run, "writer", lambda session: write(session, seed)),
        }
        errors = {name: future.exception(timeout=30) for name, future in futures.items()}
    event.remove(engine, "after_cursor_execute", after_statement)
    return {name: error for name, error in errors.items() if error is not None}


class TestDeletionBesideAnotherWriter:
    """Two transactions that touch the account never deadlock, and no result counts it."""

    @pytest.fixture
    def engine(self, postgresql_with_schema) -> Iterator[Engine]:
        engine = _engine(postgresql_with_schema)
        yield engine
        engine.dispose()

    @pytest.mark.parametrize(
        ("holder", "writer", "removed"),
        [
            *(("writer", writer, UUID(int=1)) for writer in _WRITERS),
            # The invitation is to a project the deletion does not lock, so it only goes first.
            *(("deletion", writer, UUID(int=1)) for writer in _WRITERS if writer != _INVITING),
            # Each place of the removed project in the id order catches one wrong lock order.
            ("writer", "second account deleted", UUID(int=9)),
            ("deletion", "second account deleted", UUID(int=9)),
        ],
    )
    def test_both_end_and_no_result_counts_the_account(self, engine, holder, writer, removed):
        """
        GIVEN another writer of a project that the account touches
        WHEN it runs against the deletion, either one holding its locks first
        THEN no deadlock or other failure comes out, only a refusal the API declares, and no
            row or result counts a deleted account
        """
        # GIVEN
        seed = _seed(engine, removed)
        lock: tuple[str, ...] = ("FOR ",)
        if holder == "writer":
            # An invitation blocks the deletion only once its row refers to the account.
            mark = ("INSERT INTO invitations",) if writer == _INVITING else lock
        elif writer in _REFUSED_AFTER_THE_DELETION:
            mark = ("FROM users", "FOR UPDATE")
        else:
            mark = lock

        # WHEN
        errors = _race(engine, seed, _WRITERS[writer], holder, mark)

        # THEN
        refused: dict[str, type[BaseException]] = {}
        if holder == "deletion" and writer in _REFUSED_AFTER_THE_DELETION:
            refused["writer"] = _REFUSED_AFTER_THE_DELETION[writer]
        if holder == "writer" and writer == "project handed to the account":
            refused["deletion"] = AccountHasOwnedProjectsError
        assert {name: type(error) for name, error in errors.items()} == refused, errors

        gone = [] if "deletion" in refused else [seed.account]
        if writer == "second account deleted":
            gone.append(seed.colleague)
        with Session(engine) as check:
            for user_id in gone:
                assert check.get(User, user_id) is None
            assert (check.get(Project, seed.removed) is None) == (seed.account in gone)
            for model, column in [
                (ProjectMember, ProjectMember.user_id),
                (ExpertOpinion, ExpertOpinion.user_id),
                (Invitation, Invitation.invitee_id),
            ]:
                assert check.exec(select(model).where(column.in_(gone))).first() is None
            for project_id in (SHARED, OTHER):
                opinions = check.exec(
                    select(ExpertOpinion.user_id).where(ExpertOpinion.project_id == project_id)
                ).all()
                counted = check.exec(
                    select(CalculationResult.num_experts).where(
                        CalculationResult.project_id == project_id
                    )
                ).all()
                assert counted == ([len(opinions)] if opinions else [])
