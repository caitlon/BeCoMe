"""A password change ends every session from before it and none from after it.

The change and the reset record a cutoff per user, and a token whose issue time is earlier
is refused. The order has to hold within one second too, and for a sign-in or a refresh that
is under way while the password changes.
"""

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from api.auth.jwt import create_token_pair, decode_token
from api.auth.revocation_store import RevocationStoreError, get_revocation_store
from api.routes import auth as auth_routes
from api.services.password_reset_service import PasswordResetService
from api.services.user_service import UserService
from tests.integration.api.conftest import register_verified
from tests.shared.helpers import DEFAULT_TEST_PASSWORD, auth_header, mock_datetime_offset

EMAIL = "cutoff@example.com"
NEW_PASSWORD = "BrandNewPass456!"  # pragma: allowlist secret


def _sign_in(client: TestClient, password: str) -> dict[str, str]:
    """Sign in and return the answer with its two tokens."""
    response = client.post("/api/v1/auth/login", data={"username": EMAIL, "password": password})
    assert response.status_code == 200
    return response.json()


def _user_id(client: TestClient) -> UUID:
    token = _sign_in(client, DEFAULT_TEST_PASSWORD)["access_token"]
    return UUID(client.get("/api/v1/auth/me", headers=auth_header(token)).json()["id"])


def _profile_status(client: TestClient, access_token: str) -> int:
    return client.get("/api/v1/auth/me", headers=auth_header(access_token)).status_code


def _refresh_status(client: TestClient, refresh_token: str) -> int:
    response = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    return response.status_code


def _change(client: TestClient, fake_email) -> int:
    """Change the password with a session of its own."""
    token = _sign_in(client, DEFAULT_TEST_PASSWORD)["access_token"]
    response = client.put(
        "/api/v1/users/me/password",
        headers=auth_header(token),
        json={"current_password": DEFAULT_TEST_PASSWORD, "new_password": NEW_PASSWORD},
    )
    return response.status_code


def _reset(client: TestClient, fake_email) -> int:
    """Replace the password through a mailed link."""
    client.post("/api/v1/auth/forgot-password", json={"email": EMAIL})
    token = fake_email.calls[-1]["reset_url"].split("token=")[1]
    response = client.post(
        "/api/v1/auth/reset-password", json={"token": token, "new_password": NEW_PASSWORD}
    )
    return response.status_code


@pytest.fixture(params=[_change, _reset], ids=["change", "reset"])
def replace_password(request, client, fake_email) -> Callable[[], int]:
    """Replace the password of a verified account by one of the two ways."""
    register_verified(client, EMAIL)
    return lambda: request.param(client, fake_email)


def test_sign_in_right_after_works_and_older_sessions_end(client, replace_password):
    """Both tokens of the new session are accepted, both of the old one refused."""
    # GIVEN
    before = _sign_in(client, DEFAULT_TEST_PASSWORD)

    # WHEN
    assert replace_password() == 204
    after = _sign_in(client, NEW_PASSWORD)

    # THEN
    assert _profile_status(client, after["access_token"]) == 200
    assert _refresh_status(client, after["refresh_token"]) == 200
    assert _profile_status(client, before["access_token"]) == 401
    assert _refresh_status(client, before["refresh_token"]) == 401


def test_session_opened_before_the_password_is_written_ends(client, replace_password, monkeypatch):
    """The second cutoff covers a session that starts after the first one."""
    # GIVEN a session that starts between the first cutoff and the write
    opened: list[str] = []

    def opening_first(original: Callable[..., object], user_id: UUID) -> Callable[..., object]:
        def write(*args: object) -> object:
            opened.append(create_token_pair(user_id).access_token)
            assert _profile_status(client, opened[0]) == 200
            return original(*args)

        return write

    user_id = _user_id(client)
    for service, method in (
        (UserService, "set_password"),
        (PasswordResetService, "reset_password"),
    ):
        monkeypatch.setattr(service, method, opening_first(getattr(service, method), user_id))

    # WHEN
    assert replace_password() == 204

    # THEN
    assert len(opened) == 1
    assert _profile_status(client, opened[0]) == 401


def test_store_fault_after_the_write_does_not_fail_the_request(
    client, replace_password, monkeypatch, caplog
):
    """The first cutoff still ends the old sessions, and one error record names the user."""
    # GIVEN a store that records the first cutoff only
    before = _sign_in(client, DEFAULT_TEST_PASSWORD)
    store = get_revocation_store()
    set_cutoff = store.set_user_valid_after
    cutoffs: list[datetime] = []
    changed: list[UUID] = []

    def failing_the_second_time(user_id: UUID, valid_after: datetime) -> None:
        changed.append(user_id)
        cutoffs.append(valid_after)
        if len(cutoffs) > 1:
            raise RevocationStoreError("store is down")
        set_cutoff(user_id, valid_after)

    monkeypatch.setattr(store, "set_user_valid_after", failing_the_second_time)

    # WHEN
    assert replace_password() == 204

    # THEN
    assert len(cutoffs) == 2
    [record] = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert record.event == "session_cutoff_repeat_failed"
    assert record.user_id == str(changed[0])
    assert _profile_status(client, before["access_token"]) == 401
    assert _profile_status(client, _sign_in(client, NEW_PASSWORD)["access_token"]) == 200


def test_sign_in_that_checked_the_old_password_is_refused(client, monkeypatch):
    """A change that completes between the password check and the token ends that session."""
    # GIVEN
    register_verified(client, EMAIL)
    authenticate = UserService.authenticate

    def overtaken(service: UserService, email: str, password: str):
        user = authenticate(service, email, password)
        get_revocation_store().set_user_valid_after(user.id, datetime.now(UTC))
        return user

    monkeypatch.setattr(UserService, "authenticate", overtaken)

    # WHEN
    session = _sign_in(client, DEFAULT_TEST_PASSWORD)

    # THEN
    assert _profile_status(client, session["access_token"]) == 401
    assert _refresh_status(client, session["refresh_token"]) == 401


@pytest.mark.parametrize("has_session_id", [True, False], ids=["session", "legacy"])
def test_refresh_during_a_change_is_refused(client, monkeypatch, has_session_id):
    """The new pair is as old as the token it replaces, whenever the cutoff is stored."""
    # GIVEN a cutoff taken before the refresh starts and stored after it read the old token
    register_verified(client, EMAIL)
    session = _sign_in(client, DEFAULT_TEST_PASSWORD)
    cutoff = datetime.now(UTC)
    decode = auth_routes.decode_refresh_token

    def overtaken(token: str, store):
        payload = decode(token, store)
        store.set_user_valid_after(payload.user_id, cutoff)
        return payload if has_session_id else replace(payload, sid="")

    with monkeypatch.context() as patched:
        patched.setattr(auth_routes, "decode_refresh_token", overtaken)

        # WHEN
        rotated = client.post(
            "/api/v1/auth/refresh", json={"refresh_token": session["refresh_token"]}
        ).json()

    # THEN
    assert _profile_status(client, rotated["access_token"]) == 401
    assert _refresh_status(client, rotated["refresh_token"]) == 401


def test_error_after_the_write_still_ends_the_sessions(client, replace_password, monkeypatch):
    """The second cutoff is set although the service raises once the password is written."""
    # GIVEN
    cutoffs: list[datetime] = []
    monkeypatch.setattr(
        get_revocation_store(), "set_user_valid_after", lambda _user, at: cutoffs.append(at)
    )
    for service, method in (
        (UserService, "set_password"),
        (PasswordResetService, "reset_password"),
    ):
        monkeypatch.setattr(service, method, MagicMock(side_effect=RuntimeError("no refresh")))

    # WHEN
    with pytest.raises(RuntimeError, match="no refresh"):
        replace_password()

    # THEN
    assert len(cutoffs) == 2


def test_refresh_long_after_the_sign_in_gives_live_tokens(client):
    """The new pair keeps the issue time of the sign-in and lives its full time from now."""
    # GIVEN a session older than an access token lives
    register_verified(client, EMAIL)
    user_id = _user_id(client)
    started = datetime.now(UTC) - timedelta(days=2)
    with mock_datetime_offset("api.auth.jwt.datetime", timedelta(days=2)):
        session = create_token_pair(user_id, issued_at=started)
    store = get_revocation_store()
    store.start_session(session.sid, session.jti, 60)

    # WHEN the pair is refreshed twice
    refresh_token = session.refresh_token
    for _ in range(2):
        response = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
        refresh_token = response.json()["refresh_token"]

    # THEN the last pair works, and a cutoff after the sign-in still ends it
    access_token = response.json()["access_token"]
    assert _profile_status(client, access_token) == 200
    assert decode_token(access_token, "access", store).issued_at == started
    store.set_user_valid_after(user_id, started + timedelta(seconds=1))
    assert _profile_status(client, access_token) == 401
    assert _refresh_status(client, refresh_token) == 401
