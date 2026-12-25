"""PostgreSQL integration tests for database operations.

These tests require PostgreSQL to be installed and available.
They will be skipped if pg_ctl is not found in PATH.

Run with: uv run pytest tests/integration/api/db/test_postgres_integration.py -v
"""

import json
import shutil
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sentry_sdk.utils import event_from_exception
from sqlalchemy import create_engine, delete, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlmodel import Session, select

from api.db.error_text import format_exception_safely
from api.db.models import (
    CalculationResult,
    EmailVerificationToken,
    ExpertOpinion,
    Invitation,
    MemberRole,
    Project,
    ProjectMember,
    User,
)
from api.exceptions import (
    AdminCannotLeaveProjectError,
    InvitationNotFoundError,
    ProjectNotFoundError,
    ProjectOwnershipChangedError,
    ScaleExcludesOpinionsError,
)
from api.schemas.project import ProjectUpdate
from api.sentry_filter import scrub_request_data
from api.services import account_deletion_service, opinion_service, project_membership_service
from api.services.account_deletion_service import AccountDeletionService
from api.services.calculation_service import CalculationService
from api.services.invitation_service import InvitationService
from api.services.opinion_service import OpinionService
from api.services.project_lock import lock_project_for, lock_projects
from api.services.project_membership_service import ProjectMembershipService
from api.services.project_query_service import ProjectQueryService
from api.services.project_service import ProjectService
from api.services.user_service import UserService
from tests.shared.database_errors import SENTINEL
from tests.shared.helpers import add_project
from tests.shared.postgres_servers import (
    OWNER_LOCK,
    folder_of_runs,
    running_servers,
    stop_servers_of_dead_runs,
)
from tests.shared.sentry_capture import event_builder_client

# Skip all tests in this module if PostgreSQL is not installed
pytestmark = pytest.mark.skipif(
    not shutil.which("pg_ctl"),
    reason="PostgreSQL not installed (pg_ctl not found in PATH)",
)


@pytest.fixture
def pg_engine(postgresql_with_schema):
    """Create PostgreSQL engine for testing."""
    info = postgresql_with_schema.info
    connection = f"postgresql+psycopg2://{info.user}:@{info.host}:{info.port}/{info.dbname}"
    engine = create_engine(connection)
    yield engine
    engine.dispose()


def _admin_of(pg_engine, project_id: UUID) -> UUID:
    """Read the id of a project's admin."""
    with Session(pg_engine) as session:
        return session.get(Project, project_id).admin_id


@pytest.fixture
def pg_session(pg_engine):
    """PostgreSQL session for integration tests."""
    session = scoped_session(sessionmaker(bind=pg_engine))
    yield session
    session.rollback()
    session.close()


def _tables(connection) -> set[str]:
    """Return the names of the tables in the public schema of a database."""
    rows = connection.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    return {name for (name,) in rows}


def _data_folder(connection) -> str:
    """Return the data folder of the server behind a connection."""
    return connection.execute("SHOW data_directory").fetchone()[0]


class TestServerOfTheProcess:
    """Every PostgreSQL test of a process uses the one server of ``postgresql_proc``."""

    def test_both_kinds_of_database_are_on_one_server(self, postgresql, postgresql_with_schema):
        """
        GIVEN an empty database and a database with the schema
        WHEN their tables and their servers are read
        THEN only the second has the tables of the models, and both are on the same server
        """
        assert _tables(postgresql) == set()
        assert {"users", "projects"} <= _tables(postgresql_with_schema)
        assert _data_folder(postgresql) == _data_folder(postgresql_with_schema)

    def test_a_running_process_keeps_its_server(
        self, postgresql, postgresql_proc, tmp_path_factory
    ):
        """
        GIVEN the server of this process, the only one in its base temp folder
        WHEN the servers of dead runs are stopped, as another run does before it starts one
        THEN the server is still there and answers
        """
        # GIVEN
        base_temp = tmp_path_factory.getbasetemp()
        servers = running_servers(base_temp)
        assert [str(data) for data in servers.values()] == [postgresql_proc.datadir]
        assert (base_temp / OWNER_LOCK).is_file()

        # WHEN
        stop_servers_of_dead_runs(folder_of_runs(base_temp))

        # THEN
        assert running_servers(base_temp) == servers
        assert _data_folder(postgresql) == postgresql_proc.datadir


class TestForeignKeyEnforcement:
    """Tests for PostgreSQL foreign key constraint enforcement."""

    def test_foreign_key_constraint_enforced(self, pg_session):
        """
        GIVEN a membership with non-existent user_id
        WHEN saved to PostgreSQL
        THEN IntegrityError is raised (FK constraint violation)
        """
        # GIVEN
        admin = User(
            email="admin@example.com",
            hashed_password="hash",
            first_name="Admin",
            last_name="User",
        )
        pg_session.add(admin)
        pg_session.commit()

        project = add_project(pg_session, admin, name="Test Project")
        pg_session.commit()

        # Non-existent user UUID
        fake_user_id = uuid4()

        # WHEN/THEN: PostgreSQL enforces FK constraint
        membership = ProjectMember(
            project_id=project.id,
            user_id=fake_user_id,
            role=MemberRole.EXPERT,
        )
        pg_session.add(membership)
        with pytest.raises(IntegrityError):
            pg_session.commit()
        pg_session.rollback()

    def test_cascade_delete_with_fk_enforcement(self, pg_session):
        """
        GIVEN a project with members, opinions, and result
        WHEN the project is deleted in PostgreSQL
        THEN all related records are cascade deleted
        """
        # GIVEN
        admin = User(
            email="admin@example.com",
            hashed_password="hash",
            first_name="Admin",
            last_name="User",
        )
        expert = User(
            email="expert@example.com",
            hashed_password="hash",
            first_name="Expert",
            last_name="User",
        )
        pg_session.add_all([admin, expert])
        pg_session.commit()

        project = add_project(pg_session, admin, name="Test Project")
        pg_session.commit()

        membership = ProjectMember(
            project_id=project.id,
            user_id=expert.id,
            role=MemberRole.EXPERT,
        )
        opinion = ExpertOpinion(
            project_id=project.id,
            user_id=expert.id,
            position="Expert",
            lower_bound=5.0,
            peak=10.0,
            upper_bound=15.0,
        )
        result = CalculationResult(
            project_id=project.id,
            best_compromise_lower=5.0,
            best_compromise_peak=10.0,
            best_compromise_upper=15.0,
            arithmetic_mean_lower=5.0,
            arithmetic_mean_peak=10.0,
            arithmetic_mean_upper=15.0,
            median_lower=5.0,
            median_peak=10.0,
            median_upper=15.0,
            max_error=0.5,
            num_experts=1,
        )
        pg_session.add_all([membership, opinion, result])
        pg_session.commit()

        membership_id = membership.id
        opinion_id = opinion.id
        result_id = result.id

        # WHEN
        pg_session.delete(project)
        pg_session.commit()

        # THEN: all related records should be deleted
        assert pg_session.get(ProjectMember, membership_id) is None
        assert pg_session.get(ExpertOpinion, opinion_id) is None
        assert pg_session.get(CalculationResult, result_id) is None

    def test_cascade_delete_verification_token_with_fk_enforcement(self, pg_session):
        """
        GIVEN a user with an email verification token
        WHEN the user is deleted in PostgreSQL
        THEN the token is cascade deleted
        """
        # GIVEN
        user = User(
            email="verify@example.com",
            hashed_password="hash",
            first_name="Verify",
            last_name="User",
        )
        pg_session.add(user)
        pg_session.commit()

        token = EmailVerificationToken(
            user_id=user.id,
            token_hash="e" * 64,
            hashed_password="hash",
            first_name="Test",
            last_name="User",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        pg_session.add(token)
        pg_session.commit()
        token_id = token.id

        # WHEN
        pg_session.delete(user)
        pg_session.commit()

        # THEN: the token is cascade deleted
        assert pg_session.get(EmailVerificationToken, token_id) is None

    def test_deleting_admin_with_project_is_restricted(self, pg_session):
        """
        GIVEN a user who admins a project
        WHEN the user is deleted in PostgreSQL
        THEN IntegrityError is raised (ON DELETE RESTRICT on projects.admin_id)

        This is the database backstop behind the API's 409: erasing an owner must
        not silently cascade away the project and other experts' contributions.
        """
        # GIVEN
        admin = User(
            email="restrict-admin@example.com",
            hashed_password="hash",
            first_name="Admin",
            last_name="User",
        )
        pg_session.add(admin)
        pg_session.commit()

        add_project(pg_session, admin, name="Owned Project")
        pg_session.commit()

        # WHEN/THEN: RESTRICT blocks deleting an owner who still has a project
        pg_session.delete(admin)
        with pytest.raises(IntegrityError):
            pg_session.commit()
        pg_session.rollback()


class TestConcurrentAccess:
    """Tests for concurrent database access patterns."""

    def test_concurrent_unique_constraint_violation(self, pg_engine):
        """
        GIVEN multiple threads trying to create user with same email
        WHEN executed concurrently
        THEN only one succeeds, others raise IntegrityError

        Note: Each thread needs its own session for proper isolation.
        """
        email = "concurrent@example.com"
        results = {"success": 0, "errors": 0}

        def create_user_in_thread():
            """Create user in a separate session."""
            session = scoped_session(sessionmaker(bind=pg_engine))
            try:
                user = User(
                    email=email,
                    hashed_password="hash",
                    first_name="Test",
                    last_name="User",
                )
                session.add(user)
                session.commit()
                return "success"
            except IntegrityError:
                session.rollback()
                return "error"
            finally:
                session.close()

        # WHEN: 5 threads try to create user with same email
        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(create_user_in_thread) for _ in range(5)]
            for future in as_completed(futures):
                if future.result() == "success":
                    results["success"] += 1
                else:
                    results["errors"] += 1

        # THEN: exactly one should succeed
        assert results["success"] == 1
        assert results["errors"] == 4


class TestConcurrentRecalculation:
    """Tests that concurrent opinion changes in one project leave a complete result."""

    @staticmethod
    def _seed_project(pg_engine) -> tuple[UUID, UUID, UUID]:
        """Commit a project with two experts and return (project_id, user_1_id, user_2_id)."""
        with Session(pg_engine) as setup:
            admin = User(
                email="admin@example.com", hashed_password="x", first_name="A", last_name="A"
            )
            expert_1 = User(
                email="one@example.com", hashed_password="x", first_name="One", last_name="One"
            )
            expert_2 = User(
                email="two@example.com", hashed_password="x", first_name="Two", last_name="Two"
            )
            setup.add_all([admin, expert_1, expert_2])
            setup.flush()
            project = add_project(setup, admin, name="Concurrent")
            setup.commit()
            return project.id, expert_1.id, expert_2.id

    @staticmethod
    def _open_session(pg_engine) -> Session:
        """Open a session that fails on a lock wait instead of hanging a broken run."""
        session = Session(pg_engine)
        session.exec(text("SET lock_timeout = '5s'"))
        return session

    @staticmethod
    def _flush_opinion(session: Session, project_id: UUID, user_id: UUID) -> None:
        """Add an opinion and flush it, which takes a key-share lock on the project row."""
        session.add(
            ExpertOpinion(
                project_id=project_id,
                user_id=user_id,
                position="Expert",
                lower_bound=10.0,
                peak=20.0,
                upper_bound=30.0,
            )
        )
        session.flush()

    @staticmethod
    def _stored_expert_count(pg_engine, project_id: UUID) -> int:
        """Read num_experts of the committed result."""
        with Session(pg_engine) as check:
            return (
                check.exec(
                    select(CalculationResult).where(CalculationResult.project_id == project_id)
                )
                .one()
                .num_experts
            )

    def test_second_recalculation_waits_and_sees_the_first_opinion(self, pg_engine):
        """
        GIVEN two transactions that each add an opinion to the same project
        WHEN the first has staged its recalculation and the second starts its own
        THEN the second waits for the first to commit, so the stored result counts both
        """
        # GIVEN: a project and two experts, committed
        project_id, user_1_id, user_2_id = self._seed_project(pg_engine)

        def second_transaction() -> None:
            with self._open_session(pg_engine) as session:
                self._flush_opinion(session, project_id, user_2_id)
                CalculationService(session).stage_recalculation(project_id)
                session.commit()

        # WHEN: the first transaction holds the project lock while the second tries to run
        with self._open_session(pg_engine) as first, ThreadPoolExecutor(max_workers=1) as executor:
            self._flush_opinion(first, project_id, user_1_id)
            CalculationService(first).stage_recalculation(project_id)
            future = executor.submit(second_transaction)
            time.sleep(1.0)
            still_waiting = not future.done()
            first.commit()
            future.result(timeout=30)

        # THEN
        assert still_waiting
        assert self._stored_expert_count(pg_engine, project_id) == 2

    def test_both_opinions_flushed_before_either_recalculation_does_not_deadlock(self, pg_engine):
        """
        GIVEN two transactions that have both flushed an opinion into the same project
        WHEN each then stages its recalculation
        THEN the second waits for the first without a deadlock, and the result counts both
        """
        # GIVEN: a project and two experts, committed
        project_id, user_1_id, user_2_id = self._seed_project(pg_engine)
        second_flushed = threading.Event()
        go = threading.Event()

        def second_transaction() -> None:
            with self._open_session(pg_engine) as session:
                self._flush_opinion(session, project_id, user_2_id)
                second_flushed.set()
                go.wait(timeout=10)
                CalculationService(session).stage_recalculation(project_id)
                session.commit()

        # WHEN: both opinions are flushed, then the first transaction recalculates
        with self._open_session(pg_engine) as first, ThreadPoolExecutor(max_workers=1) as executor:
            self._flush_opinion(first, project_id, user_1_id)
            future = executor.submit(second_transaction)
            try:
                assert second_flushed.wait(timeout=10)
                CalculationService(first).stage_recalculation(project_id)
            finally:
                go.set()
            time.sleep(1.0)
            still_waiting = not future.done()
            first.commit()
            future.result(timeout=30)

        # THEN
        assert still_waiting
        assert self._stored_expert_count(pg_engine, project_id) == 2

    def test_project_delete_during_opinion_write_does_not_deadlock(self, pg_engine):
        """
        GIVEN a project with a stored result and an opinion write that holds the project lock
        WHEN the project is deleted before that write recalculates
        THEN the delete waits for the write instead of deadlocking, and the project is gone
        """
        # GIVEN: a project with one committed opinion and its stored result
        project_id, user_1_id, user_2_id = self._seed_project(pg_engine)
        with self._open_session(pg_engine) as setup:
            self._flush_opinion(setup, project_id, user_1_id)
            CalculationService(setup).stage_recalculation(project_id)
            setup.commit()
        write_holds_lock = threading.Event()
        admin_id = _admin_of(pg_engine, project_id)

        def delete_transaction() -> None:
            with self._open_session(pg_engine) as session:
                assert write_holds_lock.wait(timeout=10)
                ProjectService(session).delete_project(project_id, admin_id=admin_id)

        # WHEN: the delete starts while the opinion write holds the project lock, and the
        # write then recalculates, which updates the result row
        with self._open_session(pg_engine) as write, ThreadPoolExecutor(max_workers=1) as executor:
            self._flush_opinion(write, project_id, user_2_id)
            write.exec(
                select(Project).where(Project.id == project_id).with_for_update(key_share=True)
            )
            future = executor.submit(delete_transaction)
            write_holds_lock.set()
            time.sleep(0.5)
            CalculationService(write).stage_recalculation(project_id)
            write.commit()
            future.result(timeout=30)

        # THEN
        with Session(pg_engine) as check:
            assert check.get(Project, project_id) is None
            assert (
                check.exec(
                    select(CalculationResult).where(CalculationResult.project_id == project_id)
                ).first()
                is None
            )


class TestProjectDeleteAgainstOpinionWriters:
    """Tests that deleting a project while a writer changes its opinions does not deadlock."""

    @staticmethod
    def _seed_expert_with_opinion(pg_engine) -> tuple[UUID, UUID]:
        """Commit a project, one expert member, the opinion and the result; return the ids."""
        project_id, expert_id, _ = TestConcurrentRecalculation._seed_project(pg_engine)
        with TestConcurrentRecalculation._open_session(pg_engine) as setup:
            setup.add(
                ProjectMember(project_id=project_id, user_id=expert_id, role=MemberRole.EXPERT)
            )
            TestConcurrentRecalculation._flush_opinion(setup, project_id, expert_id)
            CalculationService(setup).stage_recalculation(project_id)
            setup.commit()
        return project_id, expert_id

    @staticmethod
    def _race_with_project_delete(
        pg_engine, monkeypatch, project_id: UUID, write: Callable[[Session], object]
    ) -> list[BaseException]:
        """Run ``write`` and delete the project while the write is about to recalculate.

        The write pauses just before it stages the recalculation, when it has already changed
        its own rows; the delete starts there and takes every lock it can get.

        :return: Errors raised by either transaction
        """
        paused = threading.Event()
        stage = CalculationService.stage_recalculation

        def pausing_stage(service: CalculationService, pid: UUID) -> CalculationResult | None:
            paused.set()
            time.sleep(1.0)
            return stage(service, pid)

        monkeypatch.setattr(CalculationService, "stage_recalculation", pausing_stage)
        admin_id = _admin_of(pg_engine, project_id)

        def write_transaction() -> None:
            with TestConcurrentRecalculation._open_session(pg_engine) as session:
                write(session)

        def delete_transaction() -> None:
            assert paused.wait(timeout=10)
            with TestConcurrentRecalculation._open_session(pg_engine) as session:
                ProjectService(session).delete_project(project_id, admin_id=admin_id)

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(write_transaction), executor.submit(delete_transaction)]
            errors = [future.exception(timeout=30) for future in futures]
        return [error for error in errors if error is not None]

    @staticmethod
    def _assert_project_gone(pg_engine, project_id: UUID) -> None:
        """Check that the project and its opinions are deleted."""
        with Session(pg_engine) as check:
            assert check.get(Project, project_id) is None
            assert (
                check.exec(
                    select(ExpertOpinion).where(ExpertOpinion.project_id == project_id)
                ).first()
                is None
            )

    def test_opinion_update(self, pg_engine, monkeypatch):
        """
        GIVEN an expert's committed opinion
        WHEN the expert updates it while the admin deletes the project
        THEN neither transaction deadlocks, and the project is gone
        """
        # GIVEN
        project_id, expert_id = self._seed_expert_with_opinion(pg_engine)

        # WHEN
        errors = self._race_with_project_delete(
            pg_engine,
            monkeypatch,
            project_id,
            lambda session: OpinionService(session).upsert_opinion(
                project_id, expert_id, "Expert", 11.0, 21.0, 31.0, CalculationService(session)
            ),
        )

        # THEN
        assert errors == []
        self._assert_project_gone(pg_engine, project_id)

    def test_opinion_delete(self, pg_engine, monkeypatch):
        """
        GIVEN an expert's committed opinion
        WHEN the expert withdraws it while the admin deletes the project
        THEN neither transaction deadlocks, and the project is gone
        """
        # GIVEN
        project_id, expert_id = self._seed_expert_with_opinion(pg_engine)

        # WHEN
        errors = self._race_with_project_delete(
            pg_engine,
            monkeypatch,
            project_id,
            lambda session: OpinionService(session).delete_opinion(
                project_id, expert_id, CalculationService(session)
            ),
        )

        # THEN
        assert errors == []
        self._assert_project_gone(pg_engine, project_id)

    def test_member_removal(self, pg_engine, monkeypatch):
        """
        GIVEN an expert member with a committed opinion
        WHEN the member is removed while the admin deletes the project
        THEN neither transaction deadlocks, and the project is gone
        """
        # GIVEN
        project_id, expert_id = self._seed_expert_with_opinion(pg_engine)

        admin_id = _admin_of(pg_engine, project_id)

        # WHEN
        errors = self._race_with_project_delete(
            pg_engine,
            monkeypatch,
            project_id,
            lambda session: ProjectMembershipService(session).remove_member(
                project_id, expert_id, CalculationService(session), admin_id=admin_id
            ),
        )

        # THEN
        assert errors == []
        self._assert_project_gone(pg_engine, project_id)

    def test_member_leaving(self, pg_engine, monkeypatch):
        """
        GIVEN an expert member with a committed opinion
        WHEN the expert leaves while the admin deletes the project
        THEN neither transaction deadlocks, and the project is gone
        """
        # GIVEN
        project_id, expert_id = self._seed_expert_with_opinion(pg_engine)

        # WHEN
        errors = self._race_with_project_delete(
            pg_engine,
            monkeypatch,
            project_id,
            lambda session: ProjectMembershipService(session).leave_project(
                project_id, expert_id, CalculationService(session)
            ),
        )

        # THEN
        assert errors == []
        self._assert_project_gone(pg_engine, project_id)

    def test_account_deletion(self, pg_engine, monkeypatch):
        """
        GIVEN an expert member with a committed opinion
        WHEN the expert deletes the account while the admin deletes the project
        THEN neither transaction deadlocks, and both the project and the account are gone
        """
        # GIVEN
        project_id, expert_id = self._seed_expert_with_opinion(pg_engine)

        # WHEN
        errors = self._race_with_project_delete(
            pg_engine,
            monkeypatch,
            project_id,
            lambda session: AccountDeletionService(session).delete(expert_id, []),
        )

        # THEN
        assert errors == []
        self._assert_project_gone(pg_engine, project_id)
        with Session(pg_engine) as check:
            assert check.get(User, expert_id) is None


class TestProjectDeleteBeforeWriterLock:
    """Tests that a writer arriving after the project is deleted gets a clean refusal."""

    @staticmethod
    def _seed_expert_member(pg_engine) -> tuple[UUID, UUID]:
        """Commit a project and one expert member who has no opinion; return the ids."""
        project_id, expert_id, _ = TestConcurrentRecalculation._seed_project(pg_engine)
        with Session(pg_engine) as setup:
            setup.add(
                ProjectMember(project_id=project_id, user_id=expert_id, role=MemberRole.EXPERT)
            )
            setup.commit()
        return project_id, expert_id

    @staticmethod
    def _race_delete_before_lock(
        pg_engine, monkeypatch, project_id: UUID, write: Callable[[Session], object]
    ) -> list[BaseException]:
        """Run ``write`` so that the project deletion commits just before its first lock.

        The write stops at its first project lock, ``lock_project_for``,
        ``CalculationService.lock_project`` or, for an account deletion, ``lock_projects``,
        which is where a request lands after its membership check passed; the delete runs to
        its commit there, and only then does the write take the lock.

        :return: Errors raised by either transaction
        """
        at_lock = threading.Event()
        deleted = threading.Event()

        def waiting(lock: Callable[..., object]) -> Callable[..., object]:
            def waiting_lock(*args: object, **kwargs: object) -> object:
                if not at_lock.is_set():
                    at_lock.set()
                    assert deleted.wait(timeout=10)
                return lock(*args, **kwargs)

            return waiting_lock

        monkeypatch.setattr(
            CalculationService, "lock_project", waiting(CalculationService.lock_project)
        )
        for module in (opinion_service, project_membership_service):
            monkeypatch.setattr(module, "lock_project_for", waiting(lock_project_for))
        monkeypatch.setattr(account_deletion_service, "lock_projects", waiting(lock_projects))
        admin_id = _admin_of(pg_engine, project_id)

        def write_transaction() -> None:
            with TestConcurrentRecalculation._open_session(pg_engine) as session:
                write(session)

        def delete_transaction() -> None:
            assert at_lock.wait(timeout=10)
            try:
                with TestConcurrentRecalculation._open_session(pg_engine) as session:
                    ProjectService(session).delete_project(project_id, admin_id=admin_id)
            finally:
                deleted.set()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(write_transaction), executor.submit(delete_transaction)]
            errors = [future.exception(timeout=30) for future in futures]
        return [error for error in errors if error is not None]

    @pytest.mark.parametrize("with_opinion", [False, True])
    def test_opinion_update(self, pg_engine, monkeypatch, with_opinion):
        """
        GIVEN an expert member, with or without a committed opinion
        WHEN the project is deleted after the expert's request passed its membership check
        THEN the update is refused as project-not-found and leaves no opinion behind
        """
        # GIVEN
        if with_opinion:
            project_id, expert_id = (
                TestProjectDeleteAgainstOpinionWriters._seed_expert_with_opinion(pg_engine)
            )
        else:
            project_id, expert_id = self._seed_expert_member(pg_engine)

        # WHEN
        errors = self._race_delete_before_lock(
            pg_engine,
            monkeypatch,
            project_id,
            lambda session: OpinionService(session).upsert_opinion(
                project_id, expert_id, "Expert", 11.0, 21.0, 31.0, CalculationService(session)
            ),
        )

        # THEN
        assert [type(error) for error in errors] == [ProjectNotFoundError]
        TestProjectDeleteAgainstOpinionWriters._assert_project_gone(pg_engine, project_id)

    def test_opinion_delete(self, pg_engine, monkeypatch):
        """
        GIVEN an expert's committed opinion
        WHEN the project is deleted after the expert's withdrawal passed its membership check
        THEN the withdrawal is refused as project-not-found
        """
        # GIVEN
        project_id, expert_id = TestProjectDeleteAgainstOpinionWriters._seed_expert_with_opinion(
            pg_engine
        )

        # WHEN
        errors = self._race_delete_before_lock(
            pg_engine,
            monkeypatch,
            project_id,
            lambda session: OpinionService(session).delete_opinion(
                project_id, expert_id, CalculationService(session)
            ),
        )

        # THEN
        assert [type(error) for error in errors] == [ProjectNotFoundError]
        TestProjectDeleteAgainstOpinionWriters._assert_project_gone(pg_engine, project_id)

    def test_member_removal(self, pg_engine, monkeypatch):
        """
        GIVEN an expert member with a committed opinion
        WHEN the project is deleted after the admin's removal request passed its checks
        THEN the removal is refused as project-not-found
        """
        # GIVEN
        project_id, expert_id = TestProjectDeleteAgainstOpinionWriters._seed_expert_with_opinion(
            pg_engine
        )

        admin_id = _admin_of(pg_engine, project_id)

        # WHEN
        errors = self._race_delete_before_lock(
            pg_engine,
            monkeypatch,
            project_id,
            lambda session: ProjectMembershipService(session).remove_member(
                project_id, expert_id, CalculationService(session), admin_id=admin_id
            ),
        )

        # THEN
        assert [type(error) for error in errors] == [ProjectNotFoundError]
        TestProjectDeleteAgainstOpinionWriters._assert_project_gone(pg_engine, project_id)

    def test_member_leaving(self, pg_engine, monkeypatch):
        """
        GIVEN an expert member with a committed opinion
        WHEN the project is deleted after the expert's leave request passed its checks
        THEN the leave is refused as project-not-found
        """
        # GIVEN
        project_id, expert_id = TestProjectDeleteAgainstOpinionWriters._seed_expert_with_opinion(
            pg_engine
        )

        # WHEN
        errors = self._race_delete_before_lock(
            pg_engine,
            monkeypatch,
            project_id,
            lambda session: ProjectMembershipService(session).leave_project(
                project_id, expert_id, CalculationService(session)
            ),
        )

        # THEN
        assert [type(error) for error in errors] == [ProjectNotFoundError]
        TestProjectDeleteAgainstOpinionWriters._assert_project_gone(pg_engine, project_id)

    def test_account_deletion(self, pg_engine, monkeypatch):
        """
        GIVEN an expert member with a committed opinion
        WHEN the project is deleted after the expert's account deletion listed its projects
        THEN the account deletion still succeeds, and both the project and the account are gone
        """
        # GIVEN
        project_id, expert_id = TestProjectDeleteAgainstOpinionWriters._seed_expert_with_opinion(
            pg_engine
        )

        # WHEN
        errors = self._race_delete_before_lock(
            pg_engine,
            monkeypatch,
            project_id,
            lambda session: AccountDeletionService(session).delete(expert_id, []),
        )

        # THEN
        assert errors == []
        TestProjectDeleteAgainstOpinionWriters._assert_project_gone(pg_engine, project_id)
        with Session(pg_engine) as check:
            assert check.get(User, expert_id) is None


class TestScaleChangeAgainstOpinionWrite:
    """Tests that a scale change and an opinion write in one project do not pass each other."""

    def test_a_scale_change_waits_for_an_opinion_being_written_and_is_refused(
        self, pg_engine, monkeypatch
    ):
        """
        GIVEN an expert whose opinion is written but not yet committed
        WHEN the admin narrows the scale so that the opinion falls outside it
        THEN the change waits for the write to commit, is refused, and the scale stays
        """
        # GIVEN
        project_id, expert_id = TestProjectDeleteBeforeWriterLock._seed_expert_member(pg_engine)
        admin_id = _admin_of(pg_engine, project_id)
        written = threading.Event()
        go = threading.Event()
        stage = CalculationService.stage_recalculation

        def pausing_stage(service: CalculationService, pid: UUID) -> CalculationResult | None:
            written.set()
            assert go.wait(timeout=10)
            return stage(service, pid)

        monkeypatch.setattr(CalculationService, "stage_recalculation", pausing_stage)

        def write_transaction() -> None:
            with TestConcurrentRecalculation._open_session(pg_engine) as session:
                OpinionService(session).upsert_opinion(
                    project_id, expert_id, "Expert", 60.0, 70.0, 80.0, CalculationService(session)
                )

        def narrowing_transaction() -> None:
            with TestConcurrentRecalculation._open_session(pg_engine) as session:
                ProjectService(session).update_project(
                    project_id, ProjectUpdate(scale_max=50.0), admin_id=admin_id
                )

        # WHEN
        with ThreadPoolExecutor(max_workers=2) as executor:
            write = executor.submit(write_transaction)
            try:
                assert written.wait(timeout=10)
                change = executor.submit(narrowing_transaction)
                time.sleep(1.0)
                still_waiting = not change.done()
            finally:
                go.set()
            write.result(timeout=30)
            error = change.exception(timeout=30)

        # THEN
        assert still_waiting
        assert isinstance(error, ScaleExcludesOpinionsError)
        with Session(pg_engine) as check:
            assert check.get(Project, project_id).scale_max == 100.0


class TestTransferOwnershipStatementOrder:
    """Tests the statements a project ownership transfer sends, and their order."""

    # Membership ids that sort either side of each other, since the ORM flushes the rows
    # of one table in primary-key order.
    LOW_ID = UUID(int=1)
    HIGH_ID = UUID(int=2**128 - 2)

    @staticmethod
    def _seed(pg_engine, old_admin_membership_id: UUID, new_admin_membership_id: UUID):
        """Commit a project with an admin and an expert member; return (project_id, expert_id)."""
        with Session(pg_engine) as setup:
            admin = User(
                email="admin@example.com", hashed_password="x", first_name="A", last_name="A"
            )
            expert = User(
                email="expert@example.com", hashed_password="x", first_name="E", last_name="E"
            )
            setup.add_all([admin, expert])
            setup.flush()
            project = Project(name="Transfer", admin_id=admin.id)
            setup.add(project)
            setup.flush()
            setup.add_all(
                [
                    ProjectMember(
                        id=old_admin_membership_id,
                        project_id=project.id,
                        user_id=admin.id,
                        role=MemberRole.ADMIN,
                    ),
                    ProjectMember(
                        id=new_admin_membership_id,
                        project_id=project.id,
                        user_id=expert.id,
                        role=MemberRole.EXPERT,
                    ),
                ]
            )
            setup.commit()
            return project.id, expert.id

    @staticmethod
    def _transfer_statements(pg_engine, project_id: UUID, new_admin_id: UUID) -> list[tuple]:
        """Run the transfer and return the (statement, parameters) pairs it sent."""
        sent: list[tuple] = []

        def record(_conn, _cursor, statement, parameters, _context, _executemany):
            sent.append((statement, parameters))

        admin_id = _admin_of(pg_engine, project_id)
        with Session(pg_engine) as session:
            event.listen(pg_engine, "before_cursor_execute", record)
            try:
                ProjectService(session).transfer_ownership(
                    project_id, new_admin_id, admin_id=admin_id
                )
            finally:
                event.remove(pg_engine, "before_cursor_execute", record)
        return sent

    @staticmethod
    def _assert_ownership_settled(pg_engine, project_id: UUID, admin_id: UUID):
        """Assert, from a fresh session, that exactly one member holds ADMIN and it is the owner."""
        with Session(pg_engine) as check:
            project = check.get(Project, project_id)
            members = check.exec(
                select(ProjectMember).where(ProjectMember.project_id == project_id)
            ).all()
            admin_rows = [m for m in members if m.role == MemberRole.ADMIN]
            assert project.admin_id == admin_id
            assert [m.user_id for m in admin_rows] == [admin_id]
            assert all(m.role == MemberRole.EXPERT for m in members if m.user_id != admin_id)

    @staticmethod
    def _role_updates(sent: list[tuple]) -> list[str]:
        """Return the roles written to project_members, in the order they were sent."""
        roles = []
        for statement, parameters in sent:
            if not statement.startswith("UPDATE project_members"):
                continue
            rows = parameters if isinstance(parameters, list) else [parameters]
            roles.extend(row["role"] for row in rows)
        return roles

    @pytest.mark.parametrize(
        ("old_admin_membership_id", "new_admin_membership_id"),
        [(LOW_ID, HIGH_ID), (HIGH_ID, LOW_ID)],
        ids=["new-admin-row-sorts-last", "new-admin-row-sorts-first"],
    )
    def test_old_admin_is_demoted_before_new_admin_is_promoted(
        self, pg_engine, old_admin_membership_id, new_admin_membership_id
    ):
        """
        GIVEN a project whose two membership rows sort in either primary-key order
        WHEN ownership moves to the expert
        THEN the demotion reaches the database before the promotion, so the project never
            has two admin rows at once
        """
        # GIVEN
        project_id, expert_id = self._seed(
            pg_engine, old_admin_membership_id, new_admin_membership_id
        )

        # WHEN
        sent = self._transfer_statements(pg_engine, project_id, expert_id)

        # THEN
        assert self._role_updates(sent) == ["EXPERT", "ADMIN"]
        self._assert_ownership_settled(pg_engine, project_id, expert_id)

    def test_project_row_is_locked_before_any_member_row_is_touched(self, pg_engine):
        """
        GIVEN a project with an admin and an expert member
        WHEN ownership moves to the expert
        THEN the first statement locks the project row with FOR NO KEY UPDATE, the lock a
            project deletion and the opinion and member writers take before member rows
        """
        # GIVEN
        project_id, expert_id = self._seed(pg_engine, self.LOW_ID, self.HIGH_ID)

        # WHEN
        sent = self._transfer_statements(pg_engine, project_id, expert_id)

        # THEN
        first_statement = sent[0][0]
        assert "FROM projects" in first_statement
        assert first_statement.rstrip().endswith("FOR NO KEY UPDATE")
        self._assert_ownership_settled(pg_engine, project_id, expert_id)

    def test_a_transfer_that_lost_the_race_is_refused_and_leaves_one_admin(self, pg_engine):
        """
        GIVEN a request that read the project while X was admin
        AND another transfer that moved the project to Y and committed meanwhile
        WHEN the stale request transfers the project to Z
        THEN it is refused, and Y is still the project's one admin

        Without the check the stale transfer demotes X again, who is no longer admin, and
        promotes Z beside Y, leaving two admin rows.
        """
        # GIVEN
        with Session(pg_engine) as setup:
            users = [
                User(
                    email=f"{name}@example.com",
                    hashed_password="x",
                    first_name=name,
                    last_name=name,
                )
                for name in ("x", "y", "z")
            ]
            setup.add_all(users)
            setup.flush()
            x_id, y_id, z_id = (user.id for user in users)
            project = Project(name="Race", admin_id=x_id)
            setup.add(project)
            setup.flush()
            setup.add_all(
                [
                    ProjectMember(
                        project_id=project.id,
                        user_id=user_id,
                        role=MemberRole.ADMIN if user_id == x_id else MemberRole.EXPERT,
                    )
                    for user_id in (x_id, y_id, z_id)
                ]
            )
            setup.commit()
            project_id = project.id

        with Session(pg_engine) as session_b, Session(pg_engine) as session_a:
            project_b = session_b.get(Project, project_id)
            assert project_b.admin_id == x_id

            # WHEN another request transfers the project to Y and commits first
            ProjectService(session_a).transfer_ownership(project_id, y_id, admin_id=x_id)

            # THEN the stale request is refused
            with pytest.raises(ProjectOwnershipChangedError):
                ProjectService(session_b).transfer_ownership(project_id, z_id, admin_id=x_id)

        self._assert_ownership_settled(pg_engine, project_id, y_id)


class TestLeaveAfterTransfer:
    """An expert's leave request that raced a transfer making them the admin."""

    def test_a_stale_leave_by_the_new_admin_is_refused_and_the_membership_stays(self, pg_engine):
        """
        GIVEN a request that read the expert as an ordinary member
        AND a transfer that made the expert the admin and committed meanwhile
        WHEN the stale request leaves the project
        THEN it is refused, and the expert is still the project's admin and a member

        Without the reload after the lock the stale request deletes the admin's row and the
        database rejects it at commit with an IntegrityError.
        """
        # GIVEN
        project_id, expert_id = TestTransferOwnershipStatementOrder._seed(
            pg_engine, UUID(int=1), UUID(int=2)
        )

        with Session(pg_engine) as session_b, Session(pg_engine) as session_a:
            project_b = session_b.get(Project, project_id)
            stale = session_b.exec(
                select(ProjectMember).where(
                    ProjectMember.project_id == project_id, ProjectMember.user_id == expert_id
                )
            ).one()
            assert stale.role == MemberRole.EXPERT

            # WHEN the project moves to the expert and commits before the leave locks it
            ProjectService(session_a).transfer_ownership(
                project_id, expert_id, admin_id=project_b.admin_id
            )

            # THEN the stale leave is refused
            assert project_b.admin_id != expert_id
            with pytest.raises(AdminCannotLeaveProjectError):
                ProjectMembershipService(session_b).leave_project(
                    project_id, expert_id, CalculationService(session_b)
                )

        TestTransferOwnershipStatementOrder._assert_ownership_settled(
            pg_engine, project_id, expert_id
        )


class TestAccountErasureAfterTransfer:
    """Deleting the account of an owner who handed the project over."""

    def test_the_old_owner_can_delete_the_account_and_the_project_keeps_one_admin(self, pg_engine):
        """
        GIVEN an owner who transferred the project to an expert
        WHEN the former owner deletes the account
        THEN both steps succeed, and the project stays with exactly one admin, the expert
        """
        # GIVEN
        with Session(pg_engine) as setup:
            owner = User(
                email="owner@example.com", hashed_password="x", first_name="O", last_name="O"
            )
            expert = User(
                email="expert@example.com", hashed_password="x", first_name="E", last_name="E"
            )
            setup.add_all([owner, expert])
            setup.flush()
            project = add_project(setup, owner, name="Handed over")
            setup.add(
                ProjectMember(project_id=project.id, user_id=expert.id, role=MemberRole.EXPERT)
            )
            setup.commit()
            project_id, owner_id, expert_id = project.id, owner.id, expert.id

        # WHEN
        with Session(pg_engine) as session:
            ProjectService(session).transfer_ownership(project_id, expert_id, admin_id=owner_id)
        with Session(pg_engine) as session:
            AccountDeletionService(session).delete(owner_id, [])

        # THEN
        with Session(pg_engine) as check:
            assert check.get(User, owner_id) is None
            assert check.get(Project, project_id).admin_id == expert_id
            members = check.exec(
                select(ProjectMember).where(ProjectMember.project_id == project_id)
            ).all()
            assert [(m.user_id, m.role) for m in members] == [(expert_id, MemberRole.ADMIN)]


class TestAccountDeletionDuringPhotoChange:
    """An account deleted while a photo change holds its row."""

    def test_the_deletion_waits_and_returns_the_new_key(self, pg_engine):
        """
        GIVEN a photo change that holds the account's row and has written nothing yet
        WHEN the account is deleted
        THEN the deletion waits for the commit and returns the new key
        """
        # GIVEN
        with Session(pg_engine) as setup:
            user = User(
                email="photo@example.com",
                hashed_password="x",
                first_name="P",
                last_name="P",
                photo_url="profiles/old.jpg",
            )
            setup.add(user)
            setup.commit()
            user_id = user.id
        holding, release = threading.Event(), threading.Event()

        def hold(*_args: object) -> None:
            holding.set()
            assert release.wait(timeout=10)

        # WHEN
        with (
            TestConcurrentRecalculation._open_session(pg_engine) as change,
            TestConcurrentRecalculation._open_session(pg_engine) as deletion,
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            event.listen(change, "before_flush", hold)
            # The session holds the row as it was, so the lock has to read it again.
            before = deletion.get(User, user_id)
            assert before.photo_url == "profiles/old.jpg"
            replaced = executor.submit(
                UserService(change).replace_photo_key, user_id, "profiles/new.jpg"
            )
            try:
                assert holding.wait(timeout=10)
                deleted = executor.submit(AccountDeletionService(deletion).delete, user_id, [])
                time.sleep(0.5)
                still_waiting = not deleted.done()
            finally:
                release.set()
        # THEN
        assert still_waiting
        assert replaced.result().previous_key == "profiles/old.jpg"
        assert deleted.result() == "profiles/new.jpg"


class TestInvitationRaces:
    """An invitation that is accepted, declined and revoked at the same time."""

    @staticmethod
    def _seed(pg_engine) -> tuple[UUID, UUID, UUID, UUID]:
        """Commit a project with a pending invitation; return project, invitation, invitee, admin."""
        with Session(pg_engine) as setup:
            admin = User(
                email="admin@example.com", hashed_password="x", first_name="A", last_name="A"
            )
            invitee = User(
                email="invitee@example.com", hashed_password="x", first_name="I", last_name="I"
            )
            setup.add_all([admin, invitee])
            setup.flush()
            project = add_project(setup, admin, name="Invited")
            invitation = Invitation(
                project_id=project.id, invitee_id=invitee.id, inviter_id=admin.id
            )
            setup.add(invitation)
            setup.commit()
            return project.id, invitation.id, invitee.id, admin.id

    @staticmethod
    def _invitee_is_member(pg_engine, project_id: UUID, invitee_id: UUID) -> bool:
        with Session(pg_engine) as check:
            return (
                check.exec(
                    select(ProjectMember).where(
                        ProjectMember.project_id == project_id,
                        ProjectMember.user_id == invitee_id,
                    )
                ).first()
                is not None
            )

    @staticmethod
    def _invitation_exists(pg_engine, invitation_id: UUID) -> bool:
        with Session(pg_engine) as check:
            return check.get(Invitation, invitation_id) is not None

    @pytest.mark.parametrize("winner", ["revoke", "decline"])
    def test_an_accept_that_lost_the_race_is_refused_and_adds_no_member(self, pg_engine, winner):
        """
        GIVEN an accept request that already loaded the pending invitation
        AND a revoke or a decline that deleted the invitation and committed meanwhile
        WHEN the accept goes on
        THEN it is refused as not found and the invitee is not a member

        Without the row-count check the accept inserts the membership anyway and the
        admin's revoke is a success the database does not stand behind.
        """
        # GIVEN
        project_id, invitation_id, invitee_id, admin_id = self._seed(pg_engine)

        with Session(pg_engine) as stale, Session(pg_engine) as other:
            loaded = stale.get(Invitation, invitation_id)
            assert loaded is not None  # held, so the session cannot reload the row

            # WHEN the other request removes the invitation and commits first
            if winner == "revoke":
                InvitationService(other).revoke_invitation(project_id, invitation_id, admin_id)
            else:
                InvitationService(other).decline_invitation(invitation_id, invitee_id)

            # THEN the stale accept is refused
            with pytest.raises(InvitationNotFoundError):
                InvitationService(stale).accept_invitation(invitation_id, invitee_id)

        assert not self._invitee_is_member(pg_engine, project_id, invitee_id)
        assert not self._invitation_exists(pg_engine, invitation_id)

    def test_a_revoke_that_lost_the_race_to_an_accept_is_refused(self, pg_engine):
        """
        GIVEN a revoke request that already loaded the pending invitation
        AND an accept that committed meanwhile
        WHEN the revoke goes on
        THEN it is refused as not found, and the invitee stays a member
        """
        # GIVEN
        project_id, invitation_id, invitee_id, admin_id = self._seed(pg_engine)

        with Session(pg_engine) as stale, Session(pg_engine) as other:
            loaded = stale.get(Invitation, invitation_id)
            assert loaded is not None  # held, so the session cannot reload the row

            # WHEN
            InvitationService(other).accept_invitation(invitation_id, invitee_id)

            # THEN
            with pytest.raises(InvitationNotFoundError):
                InvitationService(stale).revoke_invitation(project_id, invitation_id, admin_id)

        assert self._invitee_is_member(pg_engine, project_id, invitee_id)
        assert not self._invitation_exists(pg_engine, invitation_id)

    def test_a_decline_that_lost_the_race_to_an_accept_is_refused(self, pg_engine):
        """
        GIVEN a decline request that already loaded the pending invitation
        AND an accept that committed meanwhile
        WHEN the decline goes on
        THEN it is refused as not found, and the invitee stays a member
        """
        # GIVEN
        project_id, invitation_id, invitee_id, _ = self._seed(pg_engine)

        with Session(pg_engine) as stale, Session(pg_engine) as other:
            loaded = stale.get(Invitation, invitation_id)
            assert loaded is not None  # held, so the session cannot reload the row

            # WHEN
            InvitationService(other).accept_invitation(invitation_id, invitee_id)

            # THEN
            with pytest.raises(InvitationNotFoundError):
                InvitationService(stale).decline_invitation(invitation_id, invitee_id)

        assert self._invitee_is_member(pg_engine, project_id, invitee_id)
        assert not self._invitation_exists(pg_engine, invitation_id)

    def test_an_accept_waiting_on_an_uncommitted_revoke_is_refused_when_it_commits(self, pg_engine):
        """
        GIVEN a revoke that has deleted the invitation row but not committed yet
        WHEN an accept reaches the same row, waits for it, and the revoke then commits
        THEN the accept is refused as not found and the invitee is not a member
        """
        # GIVEN
        project_id, invitation_id, invitee_id, _ = self._seed(pg_engine)

        def accept_transaction() -> None:
            with TestConcurrentRecalculation._open_session(pg_engine) as session:
                InvitationService(session).accept_invitation(invitation_id, invitee_id)

        # WHEN
        with (
            TestConcurrentRecalculation._open_session(pg_engine) as revoke,
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            revoke.exec(delete(Invitation).where(Invitation.id == invitation_id))
            future = executor.submit(accept_transaction)
            time.sleep(0.5)
            still_waiting = not future.done()
            revoke.commit()
            error = future.exception(timeout=30)

        # THEN
        assert still_waiting
        assert isinstance(error, InvitationNotFoundError)
        assert not self._invitee_is_member(pg_engine, project_id, invitee_id)

    def test_an_accept_that_waits_for_a_project_delete_is_refused_without_deadlock(self, pg_engine):
        """
        GIVEN a project deletion that holds the project row
        WHEN an accept of one of its invitations reaches the project lock and the delete commits
        THEN the accept is refused as not found, and the project is gone
        """
        # GIVEN
        project_id, invitation_id, invitee_id, admin_id = self._seed(pg_engine)

        def accept_transaction() -> None:
            with TestConcurrentRecalculation._open_session(pg_engine) as session:
                InvitationService(session).accept_invitation(invitation_id, invitee_id)

        # WHEN
        with (
            TestConcurrentRecalculation._open_session(pg_engine) as delete_session,
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            delete_session.exec(
                select(Project).where(Project.id == project_id).with_for_update()
            ).one()
            future = executor.submit(accept_transaction)
            time.sleep(0.5)
            still_waiting = not future.done()
            ProjectService(delete_session).delete_project(project_id, admin_id=admin_id)
            error = future.exception(timeout=30)

        # THEN
        assert still_waiting
        assert isinstance(error, InvitationNotFoundError)
        with Session(pg_engine) as check:
            assert check.get(Project, project_id) is None

    def test_a_project_delete_that_waits_for_an_accept_does_not_deadlock(
        self, pg_engine, monkeypatch
    ):
        """
        GIVEN an accept that holds the project lock
        WHEN the project deletion starts and waits for it, and the accept then commits
        THEN neither side deadlocks, the accept returns its membership, and the project is gone
        """
        # GIVEN
        project_id, invitation_id, invitee_id, admin_id = self._seed(pg_engine)
        holding = threading.Event()
        delete_waiting = threading.Event()
        lock = CalculationService.lock_project

        def pausing_lock(service: CalculationService, pid: UUID) -> bool:
            if holding.is_set():
                return lock(service, pid)
            locked = lock(service, pid)
            holding.set()
            assert delete_waiting.wait(timeout=10)
            time.sleep(0.5)
            return locked

        monkeypatch.setattr(CalculationService, "lock_project", pausing_lock)

        def accept_transaction() -> ProjectMember:
            with TestConcurrentRecalculation._open_session(pg_engine) as session:
                return InvitationService(session).accept_invitation(invitation_id, invitee_id)

        def delete_transaction() -> None:
            assert holding.wait(timeout=10)
            delete_waiting.set()
            with TestConcurrentRecalculation._open_session(pg_engine) as session:
                ProjectService(session).delete_project(project_id, admin_id=admin_id)

        # WHEN
        with ThreadPoolExecutor(max_workers=2) as executor:
            accept = executor.submit(accept_transaction)
            deletion = executor.submit(delete_transaction)
            accept_error = accept.exception(timeout=30)
            delete_error = deletion.exception(timeout=30)

        # THEN
        assert accept_error is None
        assert delete_error is None
        with Session(pg_engine) as check:
            assert check.get(Project, project_id) is None


class TestSavepointAndPartialRollback:
    """Tests for SAVEPOINT functionality in PostgreSQL."""

    def test_savepoint_partial_rollback(self, pg_session):
        """
        GIVEN a transaction with multiple operations
        WHEN one operation fails within a SAVEPOINT
        THEN only that operation is rolled back, not the entire transaction

        Uses begin_nested() for SAVEPOINT functionality.
        """
        # GIVEN: create first user successfully
        user1 = User(
            email="first@example.com",
            hashed_password="hash",
            first_name="First",
            last_name="User",
        )
        pg_session.add(user1)
        pg_session.commit()

        # WHEN: try to add duplicate in nested transaction (SAVEPOINT)
        # The savepoint allows partial rollback without losing the outer transaction
        try:
            with pg_session.begin_nested():
                user_duplicate = User(
                    email="first@example.com",  # Duplicate
                    hashed_password="hash",
                    first_name="Duplicate",
                    last_name="User",
                )
                pg_session.add(user_duplicate)
                # flush triggers the constraint check
                pg_session.flush()
        except IntegrityError:
            # Savepoint is automatically rolled back by context manager
            pass

        # Add second user after partial rollback - transaction should still work
        user2 = User(
            email="second@example.com",
            hashed_password="hash",
            first_name="Second",
            last_name="User",
        )
        pg_session.add(user2)
        pg_session.commit()

        # THEN: user1 and user2 should exist, duplicate should not
        users = pg_session.execute(select(User)).scalars().all()
        emails = [u.email for u in users]
        assert "first@example.com" in emails
        assert "second@example.com" in emails
        assert len(users) == 2


class TestTransactionIsolation:
    """Tests for transaction isolation in PostgreSQL."""

    def test_read_committed_isolation(self, pg_engine):
        """
        GIVEN two concurrent transactions
        WHEN one commits changes
        THEN the other sees committed changes (read committed)
        """
        # Session 1 creates a user and commits
        session1 = scoped_session(sessionmaker(bind=pg_engine))
        user = User(
            email="isolation@example.com",
            hashed_password="hash",
            first_name="Isolation",
            last_name="Test",
        )
        session1.add(user)
        session1.commit()
        user_id = user.id
        session1.close()

        # Session 2 should see the committed user
        session2 = scoped_session(sessionmaker(bind=pg_engine))
        found_user = session2.get(User, user_id)
        session2.close()

        # THEN
        assert found_user is not None
        assert found_user.email == "isolation@example.com"

    def test_uncommitted_changes_not_visible(self, pg_engine):
        """
        GIVEN a transaction with uncommitted changes
        WHEN another transaction queries
        THEN uncommitted changes are not visible
        """
        # GIVEN: Session 1 creates user but does NOT commit
        session1 = scoped_session(sessionmaker(bind=pg_engine))
        user = User(
            email="uncommitted@example.com",
            hashed_password="hash",
            first_name="Uncommitted",
            last_name="Test",
        )
        session1.add(user)
        session1.flush()  # Write to DB but don't commit

        # WHEN: Session 2 queries for the user
        session2 = scoped_session(sessionmaker(bind=pg_engine))
        found_user = (
            session2.execute(select(User).where(User.email == "uncommitted@example.com"))
            .scalars()
            .first()
        )

        # THEN: uncommitted user is not visible
        assert found_user is None

        # Cleanup
        session2.close()
        session1.rollback()
        session1.close()


class TestPostgreSQLSpecificFeatures:
    """Tests for PostgreSQL-specific features."""

    def test_uuid_generation(self, pg_session):
        """
        GIVEN a model with UUID primary key
        WHEN saved to PostgreSQL
        THEN UUID is properly generated and stored
        """
        # GIVEN/WHEN
        user = User(
            email="uuid@example.com",
            hashed_password="hash",
            first_name="UUID",
            last_name="Test",
        )
        pg_session.add(user)
        pg_session.commit()
        pg_session.refresh(user)

        # THEN
        assert user.id is not None
        assert isinstance(user.id, UUID)

    def test_timestamp_is_set_on_creation(self, pg_session):
        """
        GIVEN a model with timestamp field
        WHEN saved to PostgreSQL
        THEN created_at timestamp is automatically set
        """
        # GIVEN/WHEN
        user = User(
            email="timestamp@example.com",
            hashed_password="hash",
            first_name="Timestamp",
            last_name="Test",
        )
        pg_session.add(user)
        pg_session.commit()
        pg_session.refresh(user)

        # THEN
        assert user.created_at is not None


class TestMemberCountOfAPage:
    """Both lists count the members of the projects they return and of no other project."""

    @pytest.fixture
    def member(self, pg_session) -> User:
        """A user in one project and invited to another, among projects of other people."""
        users = [
            User(
                email=f"member{number}@example.com",
                hashed_password="hash",
                first_name="Member",
                last_name=str(number),
            )
            for number in range(6)
        ]
        pg_session.add_all(users)
        pg_session.flush()
        member, admin, *experts = users
        own, inviting, foreign = (
            add_project(pg_session, admin, name=name) for name in ("Own", "Inviting", "Foreign")
        )
        for project, people in ((own, [member]), (inviting, experts[:2]), (foreign, experts)):
            pg_session.add_all(
                ProjectMember(project_id=project.id, user_id=person.id) for person in people
            )
        pg_session.add(
            Invitation(project_id=inviting.id, invitee_id=member.id, inviter_id=admin.id)
        )
        pg_session.commit()
        return member

    @pytest.mark.parametrize(
        ("rows_of", "expected"),
        [
            (
                lambda session, user_id: ProjectQueryService(session).get_user_projects_with_roles(
                    user_id, limit=10
                ),
                [("Own", 2)],
            ),
            (
                lambda session, user_id: InvitationService(session).get_user_invitations(
                    user_id, limit=10
                ),
                [("Inviting", 3)],
            ),
        ],
        ids=["projects", "invitations"],
    )
    def test_memberships_are_read_by_a_condition(self, pg_engine, member, rows_of, expected):
        """
        GIVEN indexes the planner prefers, as it does by itself on a large table
        WHEN a list is read and its statement is explained
        THEN the counts are right and no node reads project_members without a condition
        """
        # GIVEN
        user_id = member.id
        sent: list[tuple[str, dict]] = []

        def record(_conn, _cursor, statement, parameters, _context, _executemany):
            sent.append((statement, parameters))

        with Session(pg_engine) as session:
            connection = session.connection()
            connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
            event.listen(connection, "before_cursor_execute", record)

            # WHEN
            rows = rows_of(session, user_id)
            [(statement, parameters)] = sent
            plan = connection.exec_driver_sql(
                f"EXPLAIN (FORMAT JSON) {statement}", parameters
            ).scalar_one()

        # THEN
        assert [(row.project.name, row.member_count) for row in rows] == expected
        reads = self._nodes_on("project_members", plan[0]["Plan"])
        assert reads
        assert [node for node in reads if not {"Index Cond", "Recheck Cond"} & node.keys()] == []

    def _nodes_on(self, table: str, node: dict) -> list[dict]:
        """Return the nodes of a plan that read the table."""
        found = [node] if node.get("Relation Name") == table else []
        for child in node.get("Plans", []):
            found += self._nodes_on(table, child)
        return found


class TestDatabaseErrorTextReduction:
    """The text of errors PostgreSQL really raises is reduced before it leaves the process."""

    @staticmethod
    def _failure(pg_session, statement):
        """Run ``statement`` and return the ``exc_info`` of the error it raises."""
        try:
            statement()
        except Exception:
            exc_info = sys.exc_info()
            pg_session.rollback()
            return exc_info
        raise AssertionError("the statement did not fail")

    def _assert_reduced(self, exc_info, *expected):
        """Check the log text and the Sentry event of ``exc_info`` against the sentinel."""
        assert SENTINEL in str(exc_info[1].orig), "the driver's own text must carry the value"
        logged = format_exception_safely(exc_info)
        assert logged is not None
        with event_builder_client():
            event, hint = event_from_exception(exc_info)
        sent = json.dumps(scrub_request_data(event, hint), default=str)
        for output in (logged, sent):
            assert SENTINEL not in output
            assert "DETAIL" not in output
            for part in expected:
                assert part in output

    def test_unique_violation_keeps_sqlstate_and_constraint_name(self, pg_session):
        """
        GIVEN a user whose e-mail address carries a sentinel value
        WHEN a second user with the same address is committed
        THEN the log text and the Sentry event hold the SQLSTATE and the constraint name
        AND neither holds the address or the DETAIL line
        """
        # GIVEN
        email = f"{SENTINEL}@example.com"
        pg_session.add(User(email=email, hashed_password="hash", first_name="A", last_name="B"))
        pg_session.commit()
        pg_session.add(User(email=email, hashed_password="hash", first_name="C", last_name="D"))

        # WHEN
        exc_info = self._failure(pg_session, pg_session.commit)

        # THEN
        self._assert_reduced(exc_info, "SQLSTATE 23505", "constraint ix_users_email", "table users")

    def test_invalid_uuid_keeps_sqlstate(self, pg_session):
        """
        GIVEN a value with a sentinel that is not a UUID
        WHEN PostgreSQL is asked to cast it to a UUID
        THEN the log text and the Sentry event hold the SQLSTATE and not the value
        """
        # GIVEN
        statement = text("SELECT CAST(:value AS uuid)")

        # WHEN
        exc_info = self._failure(
            pg_session, lambda: pg_session.execute(statement, {"value": SENTINEL})
        )

        # THEN
        self._assert_reduced(exc_info, "SQLSTATE 22P02", "invalid input syntax for type uuid")
