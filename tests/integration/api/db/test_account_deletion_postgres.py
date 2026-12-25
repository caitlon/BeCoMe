"""The deletion of an account against other writers, on PostgreSQL.

The refusals go through the HTTP API, and the other writer commits through an engine of its own at
a chosen point of the deletion.

Run with: uv run pytest tests/integration/api/db/test_account_deletion_postgres.py -v
"""

import shutil
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from typing import NamedTuple
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event
from sqlmodel import Session, select

from api.db.models import (
    CalculationResult,
    Project,
    User,
)
from api.dependencies import get_storage_service
from api.services.calculation_service import CalculationService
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
