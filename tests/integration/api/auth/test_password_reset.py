"""Integration tests for the password reset endpoints.

Uses shared fixtures from conftest.py (client, client_with_session) and the recording
``fake_email`` sender from the auth conftest, which captures the raw reset token the
API never returns in a response.
"""

import asyncio
import hashlib
from datetime import timedelta
from unittest.mock import patch

import pytest
from sqlmodel import select

from api.auth.login_throttle import InMemoryLoginThrottle, get_login_throttle
from api.auth.revocation_store import RevocationStoreError, get_revocation_store
from api.db.models import PasswordResetToken, User
from api.db.utils import utc_now
from api.dependencies import get_email_service
from api.services.email.base import EmailSender
from api.services.email.exceptions import EmailSendError
from api.services.password_reset_service import PasswordResetService
from tests.integration.api.auth.conftest import FakeEmailSender
from tests.integration.api.conftest import register, register_verified
from tests.shared.helpers import DEFAULT_TEST_PASSWORD, auth_header

NEW_PASSWORD = "BrandNewPass456!"


def _captured_token(sender: FakeEmailSender) -> str:
    """Extract the raw reset token from the last captured reset URL."""
    reset_url = sender.calls[-1]["reset_url"]
    return reset_url.split("token=")[1]


class TestForgotPassword:
    """Tests for POST /api/v1/auth/forgot-password."""

    def test_returns_202_and_sends_for_existing_user(self, client, fake_email):
        """A known email gets a 202 and triggers exactly one send."""
        # GIVEN
        register_verified(client, "user@example.com")

        # WHEN
        response = client.post("/api/v1/auth/forgot-password", json={"email": "user@example.com"})

        # THEN
        assert response.status_code == 202
        assert len(fake_email.calls) == 1
        assert fake_email.calls[0]["to_email"] == "user@example.com"

    def test_second_rapid_request_is_throttled(self, client, fake_email):
        """A second forgot-password for the same address within the cooldown sends no email."""
        # GIVEN
        register_verified(client, "user@example.com")

        # WHEN two requests fire back to back
        first = client.post("/api/v1/auth/forgot-password", json={"email": "user@example.com"})
        second = client.post("/api/v1/auth/forgot-password", json={"email": "user@example.com"})

        # THEN both look identical to the caller, but only the first email is sent
        assert first.status_code == second.status_code == 202
        assert len(fake_email.calls) == 1

    def test_returns_202_without_sending_for_unknown_email(self, client, fake_email):
        """An unknown email gets a 202 but triggers no send (anti-enumeration)."""
        # WHEN
        response = client.post("/api/v1/auth/forgot-password", json={"email": "nobody@example.com"})

        # THEN
        assert response.status_code == 202
        assert fake_email.calls == []

    def test_response_identical_for_known_and_unknown(self, client, fake_email):
        """Status and body are identical whether or not the email exists."""
        # GIVEN
        register_verified(client, "known@example.com")

        # WHEN
        known = client.post("/api/v1/auth/forgot-password", json={"email": "known@example.com"})
        unknown = client.post("/api/v1/auth/forgot-password", json={"email": "ghost@example.com"})

        # THEN
        assert known.status_code == unknown.status_code == 202
        assert known.json() == unknown.json()

    def test_the_link_is_issued_off_the_event_loop(self, client, fake_email, monkeypatch):
        """
        GIVEN a registered user
        WHEN forgot-password issues the link, which can wait for a lock of the database
        THEN it runs in a worker thread, so the wait stops no other request
        """
        # GIVEN
        register(client, email="known@example.com")
        issue = PasswordResetService.create_reset_token
        on_the_loop = []

        def issue_and_look(service: PasswordResetService, email: str) -> str | None:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                on_the_loop.append(False)
            else:
                on_the_loop.append(True)
            return issue(service, email)

        monkeypatch.setattr(PasswordResetService, "create_reset_token", issue_and_look)

        # WHEN
        response = client.post("/api/v1/auth/forgot-password", json={"email": "known@example.com"})

        # THEN
        assert response.status_code == 202
        assert on_the_loop == [False]

    def test_returns_202_even_when_email_send_fails(self, client):
        """A provider send failure is swallowed; the response is still 202."""

        # GIVEN: an email sender that raises on send
        class FailingEmailSender(EmailSender):
            """Simulate a provider that fails on every send."""

            async def send_password_reset(
                self, *, to_email: str, reset_url: str, language: str
            ) -> None:
                """Raise to simulate a provider failure."""
                raise EmailSendError("send failed")

            async def send_email_verification(
                self, *, to_email: str, verify_url: str, language: str
            ) -> None:
                """Raise to simulate a provider failure."""
                raise EmailSendError("send failed")

            async def send_registration_attempt_notice(
                self, *, to_email: str, login_url: str, reset_url: str, language: str
            ) -> None:
                """Raise to simulate a provider failure."""
                raise EmailSendError("send failed")

        client.app.dependency_overrides[get_email_service] = lambda: FailingEmailSender()
        register_verified(client, "user@example.com")

        # WHEN
        response = client.post("/api/v1/auth/forgot-password", json={"email": "user@example.com"})

        # THEN
        assert response.status_code == 202


class TestForgotPasswordEmailLanguage:
    """The reset email goes out in the language the request's header names."""

    @pytest.mark.parametrize(
        ("header", "expected"),
        [
            ("cs", "cs"),
            ("cs-CZ,cs;q=0.9,en;q=0.8", "cs"),
            ("en-US,en;q=0.9", "en"),
            (None, "en"),
            (";;;,q=,==", "en"),
            ("x" * 5000, "en"),
        ],
    )
    def test_the_reset_email_language_follows_accept_language(
        self, client, fake_email, header, expected
    ):
        """
        GIVEN a registered user and a forgot-password request with a given Accept-Language
            header, or none
        WHEN it is accepted
        THEN the reset email is sent in the matching language, English by default
        """
        # GIVEN
        register_verified(client, "user@example.com")
        headers = {} if header is None else {"Accept-Language": header}

        # WHEN
        response = client.post(
            "/api/v1/auth/forgot-password", json={"email": "user@example.com"}, headers=headers
        )

        # THEN
        assert response.status_code == 202
        assert [call["language"] for call in fake_email.calls] == [expected]


class TestResetPassword:
    """Tests for POST /api/v1/auth/reset-password."""

    def test_full_round_trip(self, client, fake_email):
        """Reset swaps the password: the old one fails and the new one logs in."""
        # GIVEN
        register_verified(client, "user@example.com")
        client.post("/api/v1/auth/forgot-password", json={"email": "user@example.com"})
        token = _captured_token(fake_email)

        # WHEN
        reset = client.post(
            "/api/v1/auth/reset-password",
            json={"token": token, "new_password": NEW_PASSWORD},
        )

        # THEN
        assert reset.status_code == 204
        old_login = client.post(
            "/api/v1/auth/login",
            data={"username": "user@example.com", "password": DEFAULT_TEST_PASSWORD},
        )
        assert old_login.status_code == 401
        new_login = client.post(
            "/api/v1/auth/login",
            data={"username": "user@example.com", "password": NEW_PASSWORD},
        )
        assert new_login.status_code == 200

    def test_reset_revokes_existing_access_tokens(self, client, fake_email):
        """A password reset invalidates access tokens issued before it (M1)."""
        # GIVEN a logged-in user with a working access token
        register_verified(client, "resetrevoke@example.com")
        login = client.post(
            "/api/v1/auth/login",
            data={"username": "resetrevoke@example.com", "password": DEFAULT_TEST_PASSWORD},
        )
        access = login.json()["access_token"]
        assert client.get("/api/v1/auth/me", headers=auth_header(access)).status_code == 200

        # WHEN the password is reset
        client.post("/api/v1/auth/forgot-password", json={"email": "resetrevoke@example.com"})
        token = _captured_token(fake_email)
        reset = client.post(
            "/api/v1/auth/reset-password",
            json={"token": token, "new_password": NEW_PASSWORD},
        )
        assert reset.status_code == 204

        # THEN the old access token is rejected
        assert client.get("/api/v1/auth/me", headers=auth_header(access)).status_code == 401

    def test_store_fault_leaves_the_password_and_token_untouched(self, client, fake_email):
        """A revocation-store fault aborts the reset instead of half-applying it.

        Writing the password first would leave it changed with every pre-reset session
        still valid, the exact outcome someone resetting a compromised account is
        trying to avoid. Recording the cutoff first makes the fault a clean abort.
        """
        # GIVEN a user holding a valid reset link, and a store that cannot record the cutoff
        register_verified(client, "resetfault@example.com")
        client.post("/api/v1/auth/forgot-password", json={"email": "resetfault@example.com"})
        token = _captured_token(fake_email)

        # WHEN the reset runs into the store fault
        with patch(
            "api.auth.revocation_store.InMemoryRevocationStore.set_user_valid_after",
            side_effect=RevocationStoreError("store is down"),
        ):
            response = client.post(
                "/api/v1/auth/reset-password",
                json={"token": token, "new_password": NEW_PASSWORD},
            )

        # THEN the request fails, the old password still works, and the link is unspent
        assert response.status_code == 503

        old_login = client.post(
            "/api/v1/auth/login",
            data={"username": "resetfault@example.com", "password": DEFAULT_TEST_PASSWORD},
        )
        assert old_login.status_code == 200

        retry = client.post(
            "/api/v1/auth/reset-password",
            json={"token": token, "new_password": NEW_PASSWORD},
        )
        assert retry.status_code == 204

    def test_activation_during_the_reset_keeps_its_password(self, client, fake_email, monkeypatch):
        """An activation that commits while the reset waits for Redis decides the password."""
        # GIVEN a pending account with both links, and a store that answers after the activation
        email = "overtaken@example.com"
        register(client, email)
        activation = fake_email.verification_calls[-1]["verify_url"].split("token=")[1]
        client.post("/api/v1/auth/forgot-password", json={"email": email})
        activated: list[int] = []

        def activate_first(*_args: object) -> None:
            if not activated:
                body = {"token": activation, "password": DEFAULT_TEST_PASSWORD}
                activated.append(client.post("/api/v1/auth/verify-email", json=body).status_code)

        monkeypatch.setattr(get_revocation_store(), "set_user_valid_after", activate_first)

        # WHEN
        reset = client.post(
            "/api/v1/auth/reset-password",
            json={"token": _captured_token(fake_email), "new_password": NEW_PASSWORD},
        )

        # THEN the reset is refused and the password of the activation signs in
        assert activated == [200]
        assert reset.status_code == 400
        login = client.post(
            "/api/v1/auth/login", data={"username": email, "password": DEFAULT_TEST_PASSWORD}
        )
        assert login.status_code == 200

    def test_rejects_unknown_token(self, client):
        """An unknown token is rejected with 400."""
        # WHEN
        response = client.post(
            "/api/v1/auth/reset-password",
            json={"token": "garbage-token", "new_password": NEW_PASSWORD},
        )

        # THEN
        assert response.status_code == 400

    def test_rejects_reused_token(self, client, fake_email):
        """A token cannot be redeemed twice."""
        # GIVEN
        register_verified(client, "user@example.com")
        client.post("/api/v1/auth/forgot-password", json={"email": "user@example.com"})
        token = _captured_token(fake_email)
        first = client.post(
            "/api/v1/auth/reset-password",
            json={"token": token, "new_password": NEW_PASSWORD},
        )
        assert first.status_code == 204

        # WHEN
        second = client.post(
            "/api/v1/auth/reset-password",
            json={"token": token, "new_password": "EvenNewerPass789!"},
        )

        # THEN
        assert second.status_code == 400

    def test_rejects_weak_password(self, client, fake_email):
        """A weak new password is rejected by schema validation with 422."""
        # GIVEN
        register_verified(client, "user@example.com")
        client.post("/api/v1/auth/forgot-password", json={"email": "user@example.com"})
        token = _captured_token(fake_email)

        # WHEN
        response = client.post(
            "/api/v1/auth/reset-password",
            json={"token": token, "new_password": "weak"},
        )

        # THEN
        assert response.status_code == 422

    def test_rejects_expired_token(self, client_with_session):
        """An expired token is rejected with 400."""
        # GIVEN
        client, session = client_with_session
        register_verified(client, "user@example.com")
        user = session.exec(select(User).where(User.email == "user@example.com")).first()
        raw = "expired-integration-token"
        session.add(
            PasswordResetToken(
                user_id=user.id,
                token_hash=hashlib.sha256(raw.encode()).hexdigest(),
                expires_at=utc_now() - timedelta(minutes=1),
            )
        )
        session.commit()

        # WHEN
        response = client.post(
            "/api/v1/auth/reset-password",
            json={"token": raw, "new_password": NEW_PASSWORD},
        )

        # THEN
        assert response.status_code == 400

    def test_a_completed_reset_clears_the_login_lockout(self, client, fake_email):
        """A reset must not leave its own new password locked out by an attacker's guesses.

        Presenting a valid reset token already proves control of the address. Leaving a
        stray lockout in place afterwards would let an attacker who tripped it keep the
        account locked out of login indefinitely, simply by resuming the same failed
        guesses once the throttle's window reopens, even though the owner just proved
        they hold the mailbox and chose a new password.
        """
        # GIVEN: a login lockout, tripped by an attacker's wrong guesses
        throttle = InMemoryLoginThrottle(max_failures=2, window_seconds=3600)
        client.app.dependency_overrides[get_login_throttle] = lambda: throttle
        try:
            register_verified(client, "relocked@example.com")
            for _ in range(2):
                client.post(
                    "/api/v1/auth/login",
                    data={"username": "relocked@example.com", "password": "WrongGuess111!"},
                )
            locked = client.post(
                "/api/v1/auth/login",
                data={"username": "relocked@example.com", "password": DEFAULT_TEST_PASSWORD},
            )
            assert locked.status_code == 429

            # WHEN: the owner completes a reset
            client.post("/api/v1/auth/forgot-password", json={"email": "relocked@example.com"})
            token = _captured_token(fake_email)
            reset = client.post(
                "/api/v1/auth/reset-password",
                json={"token": token, "new_password": NEW_PASSWORD},
            )
            assert reset.status_code == 204

            # THEN: the lockout is gone, not just outrun by a new password: a locked
            # account would still answer 429 even with the correct password, since the
            # lockout is checked before the password is
            response = client.post(
                "/api/v1/auth/login",
                data={"username": "relocked@example.com", "password": NEW_PASSWORD},
            )
            assert response.status_code == 200
        finally:
            client.app.dependency_overrides.pop(get_login_throttle, None)
