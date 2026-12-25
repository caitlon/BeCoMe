"""One reset link is live at a time, and a mailed link is redeemed once, on PostgreSQL.

Both also hold for two requests at the same moment.
"""

import shutil
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, create_engine, event, text
from sqlmodel import Session, col, select

from api.auth.password import hash_password, verify_password
from api.db.models import EmailVerificationToken, PasswordResetToken, User
from api.exceptions import InvalidResetTokenError, InvalidVerificationTokenError
from api.services.email_verification_service import EmailVerificationService, PendingCredentials
from api.services.password_reset_service import PasswordResetService
from api.services.token_hash import hash_token

pytestmark = pytest.mark.skipif(
    not shutil.which("pg_ctl"),
    reason="PostgreSQL not installed (pg_ctl not found in PATH)",
)


@pytest.fixture
def pg_engine(postgresql_with_schema) -> Iterator[Engine]:
    """An engine on a PostgreSQL database with the schema."""
    info = postgresql_with_schema.info
    engine = create_engine(
        f"postgresql+psycopg2://{info.user}:@{info.host}:{info.port}/{info.dbname}"
    )
    yield engine
    engine.dispose()


@pytest.fixture
def pg_session(pg_engine) -> Iterator[Session]:
    """A session for the setup of a test."""
    with Session(pg_engine) as session:
        yield session


class TestOneRedemptionPerLink:
    """Two redemptions of one mailed link at the same moment: one of them writes."""

    PASSWORDS = ("FirstPassword1!", "SecondPassword2!")

    @staticmethod
    def _account(pg_session, *, verified: bool) -> User:
        user = User(
            email="link@example.com",
            hashed_password="hash",  # pragma: allowlist secret
            first_name="Link",
            last_name="Owner",
            email_verified_at=datetime.now(UTC) if verified else None,
        )
        pg_session.add(user)
        pg_session.commit()
        return user

    @staticmethod
    def _run_both(redeem: Callable[[str], object], passwords: tuple[str, str]) -> list[str]:
        """Redeem in two threads and return the passwords that were accepted."""
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = {password: executor.submit(redeem, password) for password in passwords}
        refused = [future.exception() for future in futures.values() if future.exception()]
        assert all(
            isinstance(error, InvalidResetTokenError | InvalidVerificationTokenError)
            for error in refused
        )
        return [password for password, future in futures.items() if not future.exception()]

    def test_a_reset_link_sets_one_password(self, pg_engine, pg_session, monkeypatch):
        """
        GIVEN two requests that have both read an unused reset token
        WHEN both write
        THEN one password is set, the other request is refused and the token is used
        """
        # GIVEN
        user_id = self._account(pg_session, verified=True).id
        url = PasswordResetService(pg_session).create_reset_token("link@example.com")
        token = url.split("token=")[1]
        both_have_read = threading.Barrier(2, timeout=20)

        def hash_after_both(password: str) -> str:
            both_have_read.wait()
            return hash_password(password)

        monkeypatch.setattr("api.services.password_reset_service.hash_password", hash_after_both)

        def redeem(password: str) -> None:
            with Session(pg_engine) as session:
                PasswordResetService(session).reset_password(token, password)

        # WHEN
        accepted = self._run_both(redeem, self.PASSWORDS)

        # THEN
        assert len(accepted) == 1
        with Session(pg_engine) as session:
            assert verify_password(accepted[0], session.get(User, user_id).hashed_password)
            assert session.exec(select(PasswordResetToken)).one().used_at is not None

    def test_an_activation_link_activates_once(self, pg_engine, pg_session, monkeypatch):
        """
        GIVEN two requests that have both read an unused activation token
        WHEN both write
        THEN one of them activates the account and the other is refused
        """
        # GIVEN
        user = self._account(pg_session, verified=False)
        user_id, password = user.id, self.PASSWORDS[0]
        url = EmailVerificationService(pg_session).create_verification_url(
            user, PendingCredentials(hash_password(password), "Acti", "Vated")
        )
        token = url.split("token=")[1]
        both_have_read = threading.Barrier(2, timeout=20)

        def verify_after_both(given: str, hashed: str) -> bool:
            both_have_read.wait()
            return verify_password(given, hashed)

        monkeypatch.setattr(
            "api.services.email_verification_service.verify_password", verify_after_both
        )

        def redeem(_request: str) -> None:
            with Session(pg_engine) as session:
                service = EmailVerificationService(session)
                service.activate(service.resolve_pending_activation(token), password)

        # WHEN
        accepted = self._run_both(redeem, ("first request", "second request"))

        # THEN
        assert len(accepted) == 1
        with Session(pg_engine) as session:
            assert session.get(User, user_id).email_verified_at is not None


class TestOneLiveResetLink:
    """A reset link asked for while another request of the account has not committed yet."""

    EMAIL = "live@example.com"
    PASSWORD = "NewPassword1!"  # pragma: allowlist secret

    @classmethod
    def _account(cls, pg_session) -> tuple[User, str]:
        """An account that holds one reset token already."""
        user = User(
            email=cls.EMAIL,
            hashed_password="hash",  # pragma: allowlist secret
            first_name="Live",
            last_name="Owner",
            email_verified_at=datetime.now(UTC),
        )
        pg_session.add(user)
        pg_session.commit()
        url = PasswordResetService(pg_session).create_reset_token(cls.EMAIL)
        return user, url.split("token=")[1]

    @staticmethod
    def _wait_until_blocked_or_done(engine: Engine, request: Future) -> None:
        """Wait until a request has finished or waits for a lock of the database."""
        waiting = text(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock'"
        )
        deadline = time.monotonic() + 20
        while not request.done():
            with engine.connect() as connection:
                if connection.execute(waiting).scalar():
                    return
            assert time.monotonic() < deadline, "the second request neither waits nor ends"
            time.sleep(0.01)

    def _overlap(
        self,
        engine: Engine,
        first: Callable[[Session, Callable[[], None]], object],
        second: Callable[[Session], object],
    ) -> tuple[Future, Future]:
        """Run ``second`` while ``first`` stands where it calls its pause, then let both end."""
        paused, resume = threading.Event(), threading.Event()

        def pause() -> None:
            paused.set()
            assert resume.wait(timeout=30)

        def run_first() -> object:
            with Session(engine) as session:
                return first(session, pause)

        def run_second() -> object:
            with Session(engine) as session:
                return second(session)

        with ThreadPoolExecutor(max_workers=2) as executor:
            one = executor.submit(run_first)
            try:
                while not paused.wait(timeout=0.05):
                    if one.done():
                        one.result()  # raises what stopped it
                        raise AssertionError("the first request ended without its pause")
                two = executor.submit(run_second)
                self._wait_until_blocked_or_done(engine, two)
            finally:
                resume.set()
        return one, two

    @staticmethod
    def _unused_hashes(engine: Engine) -> list[str]:
        """The hashes of the tokens that can still be redeemed."""
        with Session(engine) as session:
            statement = select(PasswordResetToken).where(col(PasswordResetToken.used_at).is_(None))
            return [token.token_hash for token in session.exec(statement)]

    def test_two_requests_leave_the_later_link(self, pg_engine, pg_session):
        """
        GIVEN a request for a reset link that has written its token and not committed
        WHEN a second request for the same account runs
        THEN only the second link stays usable
        """
        # GIVEN
        self._account(pg_session)

        def first(session: Session, pause: Callable[[], None]) -> str:
            event.listen(session, "after_flush", lambda *_: pause())
            return PasswordResetService(session).create_reset_token(self.EMAIL)

        def second(session: Session) -> str:
            return PasswordResetService(session).create_reset_token(self.EMAIL)

        # WHEN
        _, later = self._overlap(pg_engine, first, second)

        # THEN
        assert self._unused_hashes(pg_engine) == [hash_token(later.result().split("token=")[1])]

    def test_a_request_does_not_hold_up_other_rows_of_the_account(self, pg_engine, pg_session):
        """
        GIVEN a request for a reset link that has written its token and not committed
        WHEN an activation link is written for the same account
        THEN it does not wait: a row that only refers to the account needs no turn
        """
        # GIVEN
        user, token = self._account(pg_session)
        activation = EmailVerificationToken(
            user_id=user.id,
            token_hash=hash_token("activation"),
            hashed_password="hash",  # pragma: allowlist secret
            first_name="Live",
            last_name="Owner",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

        def first(session: Session, pause: Callable[[], None]) -> None:
            event.listen(session, "after_flush", lambda *_: pause())
            PasswordResetService(session).create_reset_token(self.EMAIL)

        def second(session: Session) -> list[str]:
            session.add(activation)
            session.commit()
            return self._unused_hashes(pg_engine)

        # WHEN
        _, live_when_written = self._overlap(pg_engine, first, second)

        # THEN the first request had not committed yet
        assert live_when_written.result() == [hash_token(token)]

    def test_a_request_waits_for_a_reset_under_way(self, pg_engine, pg_session, monkeypatch):
        """
        GIVEN a reset that has written the password and not yet claimed its token
        WHEN a new link is asked for
        THEN the reset goes through, the new link comes after it, and nothing deadlocks
        """
        # GIVEN
        user, token = self._account(pg_session)
        user_id = user.id

        def first(session: Session, pause: Callable[[], None]) -> None:
            service = PasswordResetService(session)
            claim_token = service._claim_token

            def claim_after_pause(record: PasswordResetToken) -> None:
                pause()
                claim_token(record)

            monkeypatch.setattr(service, "_claim_token", claim_after_pause)
            service.reset_password(token, self.PASSWORD)

        def second(session: Session) -> str:
            return PasswordResetService(session).create_reset_token(self.EMAIL)

        # WHEN
        reset, issued = self._overlap(pg_engine, first, second)

        # THEN
        assert reset.exception() is None
        assert self._unused_hashes(pg_engine) == [hash_token(issued.result().split("token=")[1])]
        with Session(pg_engine) as session:
            assert verify_password(self.PASSWORD, session.get(User, user_id).hashed_password)
