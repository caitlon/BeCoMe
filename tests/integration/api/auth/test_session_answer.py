"""Where the tokens of a session go: into cookies for everybody, into the body for some.

A browser is told by the headers it adds itself. Its page scripts cannot read the cookies, and
the body must not hand them what the cookies keep.
"""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from api.auth.cookies import ACCESS_COOKIE, CSRF_COOKIE, CSRF_HEADER, REFRESH_COOKIE
from api.auth.jwt import session_id_from_access_token
from api.routes import auth as auth_routes
from tests.integration.api.conftest import register_verified
from tests.shared.helpers import DEFAULT_TEST_PASSWORD, auth_header

EMAIL = "answer@example.com"

BROWSERS = [
    {"Sec-Fetch-Site": "same-site"},
    {"Sec-Fetch-Site": "none"},
    {"Origin": "https://app.example.com"},
    {"Origin": "null"},
]
browsers = pytest.mark.parametrize("headers", BROWSERS, ids=lambda h: ": ".join(*h.items()))

# Node's fetch adds the first one, and it is no browser.
PROGRAMS = [{}, {"Sec-Fetch-Mode": "cors"}]
programs = pytest.mark.parametrize("headers", PROGRAMS, ids=["bare", "node"])


def _sign_in(client: TestClient, headers: dict[str, str]) -> Response:
    response = client.post(
        "/api/v1/auth/login",
        data={"username": EMAIL, "password": DEFAULT_TEST_PASSWORD},
        headers=headers,
    )
    assert response.status_code == 200
    return response


def _renew(client: TestClient, headers: dict[str, str], token: str | None = None) -> Response:
    """Renew the session of the client's jar, with a token in the body when one is given."""
    response = client.post(
        "/api/v1/auth/refresh",
        json=None if token is None else {"refresh_token": token},
        headers=headers,
    )
    assert response.status_code == 200
    return response


def _assert_in_cookies_alone(response: Response) -> None:
    """The session is there, and the body holds nothing of it."""
    body = response.json()
    assert body["access_token"] is None
    assert body["refresh_token"] is None
    assert body["expires_in"] > 0
    assert response.headers[CSRF_HEADER] == response.cookies[CSRF_COOKIE]
    for cookie in (ACCESS_COOKIE, REFRESH_COOKIE):
        assert response.cookies[cookie]
        assert response.cookies[cookie] not in response.text


def _assert_in_the_body_too(response: Response) -> None:
    body = response.json()
    assert body["access_token"] == response.cookies[ACCESS_COOKIE]
    assert body["refresh_token"] == response.cookies[REFRESH_COOKIE]


@pytest.fixture
def jar(cookie_client: TestClient) -> TestClient:
    """A client that keeps its cookies, with an account to sign in to."""
    register_verified(cookie_client, EMAIL)
    return cookie_client


class TestSignIn:
    """The answer to a sign-in."""

    @browsers
    def test_a_browser_gets_no_token_in_the_body(self, jar, headers):
        """The session comes in cookies, with the profile and the CSRF token as before."""
        response = _sign_in(jar, headers)

        _assert_in_cookies_alone(response)
        assert response.json()["user"]["email"] == EMAIL
        assert jar.get("/api/v1/auth/me").status_code == 200

    @programs
    def test_a_program_gets_the_tokens_in_the_body(self, client, headers):
        """A client without a browser signs in and goes on with the Bearer header."""
        register_verified(client, EMAIL)

        response = _sign_in(client, headers)

        _assert_in_the_body_too(response)
        token = response.json()["access_token"]
        assert client.get("/api/v1/auth/me", headers=auth_header(token)).status_code == 200


class TestRenewal:
    """The answer to a renewal, by where the refresh token stood."""

    @browsers
    @pytest.mark.parametrize("sent", ["cookie", "cookie and body", "body"])
    def test_a_browser_gets_no_token_in_the_body(self, jar, headers, sent):
        """Whatever a page puts into the request, the new pair stays in the cookies."""
        token = _sign_in(jar, {}).json()["refresh_token"]
        if sent == "body":
            jar.cookies.clear()

        response = _renew(jar, headers, None if sent == "cookie" else token)

        _assert_in_cookies_alone(response)

    @programs
    @pytest.mark.parametrize("keeps_cookies", [True, False], ids=["jar", "no jar"])
    def test_a_program_that_sends_its_token_gets_the_new_ones(self, jar, headers, keeps_cookies):
        """A session of requests or httpx sends the cookie too, without knowing it."""
        token = _sign_in(jar, {}).json()["refresh_token"]
        if not keeps_cookies:
            jar.cookies.clear()

        response = _renew(jar, headers, token)

        _assert_in_the_body_too(response)

    @programs
    @pytest.mark.parametrize("word", [None, "any-word", "sl\u016fvko"])
    def test_a_token_that_only_the_cookie_held_goes_back_in_the_cookie(self, jar, headers, word):
        """Who does not know the token in use gets no new one to read, with no header needed."""
        _sign_in(jar, {})

        response = _renew(jar, headers, word)

        _assert_in_cookies_alone(response)

    @pytest.mark.parametrize("by_cookie", [True, False], ids=["cookie", "body"])
    def test_a_token_from_before_sessions_follows_the_same_rule(self, jar, monkeypatch, by_cookie):
        """The branch that moves an old token to a session answers like the other one."""
        signed_in = _sign_in(jar, {}).json()
        session = session_id_from_access_token(signed_in["access_token"])
        decode = auth_routes.decode_refresh_token
        monkeypatch.setattr(
            auth_routes,
            "decode_refresh_token",
            lambda presented, store: replace(decode(presented, store), sid=""),
        )

        response = _renew(jar, {}, None if by_cookie else signed_in["refresh_token"])

        (_assert_in_cookies_alone if by_cookie else _assert_in_the_body_too)(response)
        assert session_id_from_access_token(response.cookies[ACCESS_COOKIE]) != session


def test_no_cache_keeps_an_answer_with_a_session(jar):
    """Both answers forbid storing, whoever asks."""
    signed_in = _sign_in(jar, {})
    renewed = _renew(jar, {}, signed_in.json()["refresh_token"])

    assert signed_in.headers["cache-control"] == "no-store"
    assert renewed.headers["cache-control"] == "no-store"
