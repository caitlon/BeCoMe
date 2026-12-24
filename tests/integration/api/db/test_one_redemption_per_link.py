"""A mailed link is redeemed once, on PostgreSQL, also by two requests at the same moment."""

import shutil
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, create_engine
from sqlmodel import Session, select

from api.auth.password import hash_password, verify_password
from api.db.models import PasswordResetToken, User
from api.exceptions import InvalidResetTokenError, InvalidVerificationTokenError
from api.services.email_verification_service import EmailVerificationService, PendingCredentials
from api.services.password_reset_service import PasswordResetService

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
