"""Tests for authentication endpoints.

Uses shared fixtures from conftest.py (client, test_engine). Registration only creates
an unverified account and login refuses those, so anything that logs in registers
through ``register_verified``. The activation flow itself lives in
test_email_verification.py.
"""

import pytest
from sqlmodel import select

from api.auth.cookies import ACCESS_COOKIE, CSRF_COOKIE, REFRESH_COOKIE
from api.db.models import User
from tests.integration.api.conftest import (
    auth_header,
    register,
    register_and_login,
    register_verified,
    stored_accounts,
)

PASSWORD = "SecurePass123!"


class TestRegister:
    """Tests for POST /api/v1/auth/register."""

    def test_register_creates_an_unverified_account(self, client):
        """Registration with valid data creates an account that still needs activating."""
        # GIVEN
        payload = {
            "email": "test@example.com",
            "password": PASSWORD,
            "first_name": "John",
            "last_name": "Doe",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN: the response carries no profile at all, only the fixed acknowledgement
        assert response.status_code == 202
        assert list(response.json()) == ["detail"]

        # AND: the account exists, unverified
        accounts = stored_accounts(client, "test@example.com")
        assert len(accounts) == 1
        assert accounts[0]["first_name"] == "John"
        assert accounts[0]["last_name"] == "Doe"
        assert accounts[0]["email_verified_at"] is None

    def test_register_without_last_name_fails(self, client):
        """Registration without last_name returns 422."""
        # GIVEN
        payload = {
            "email": "jane@example.com",
            "password": PASSWORD,
            "first_name": "Jane",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN
        assert response.status_code == 422

    def test_register_answers_identically_for_a_taken_address(self, client):
        """A second registration for the same address is indistinguishable from the first.

        This replaces the old 409: telling the caller the address is taken is exactly
        the account-existence disclosure the deferred-activation flow removes.
        """
        # GIVEN: first registration
        first = register(client, "duplicate@example.com", first_name="First")

        # WHEN: second registration with same email
        second = register(client, "duplicate@example.com", first_name="Second")

        # THEN: same status, same body
        assert first.status_code == second.status_code == 202
        assert first.json() == second.json()

        # AND: no second account was created
        assert len(stored_accounts(client, "duplicate@example.com")) == 1

    def test_register_matches_a_taken_address_case_insensitively(self, client):
        """A mixed-case repeat lands on the existing account rather than a new one."""
        # GIVEN: first registration with mixed case email
        register(client, "Test@Example.COM", first_name="First")

        # WHEN: second registration with lowercase email
        response = register(client, "test@example.com", first_name="Second")

        # THEN
        assert response.status_code == 202

        # AND: still one account, and the repeat left the stored row alone: an
        # unactivated submission takes effect only when its own link is followed
        accounts = stored_accounts(client, "test@example.com")
        assert len(accounts) == 1
        assert accounts[0]["first_name"] == "First"

    def test_register_short_password_fails(self, client):
        """Registration with password < 12 chars returns 422."""
        # GIVEN
        payload = {
            "email": "short@example.com",
            "password": "short",
            "first_name": "Short",
            "last_name": "Pass",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN
        assert response.status_code == 422

    def test_register_password_without_uppercase_fails(self, client):
        """Registration with password missing uppercase letter returns 422."""
        # GIVEN
        payload = {
            "email": "nouppercase@example.com",
            "password": "password1234!",
            "first_name": "Test",
            "last_name": "User",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN
        assert response.status_code == 422
        assert "uppercase" in response.json()["detail"][0]["msg"].lower()

    def test_register_password_without_lowercase_fails(self, client):
        """Registration with password missing lowercase letter returns 422."""
        # GIVEN
        payload = {
            "email": "nolowercase@example.com",
            "password": "PASSWORD1234!",
            "first_name": "Test",
            "last_name": "User",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN
        assert response.status_code == 422
        assert "lowercase" in response.json()["detail"][0]["msg"].lower()

    def test_register_password_without_digit_fails(self, client):
        """Registration with password missing digit returns 422."""
        # GIVEN
        payload = {
            "email": "nodigit@example.com",
            "password": "PasswordABCD!",
            "first_name": "Test",
            "last_name": "User",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN
        assert response.status_code == 422
        assert "digit" in response.json()["detail"][0]["msg"].lower()

    def test_register_password_without_special_char_fails(self, client):
        """Registration with password missing special character returns 422."""
        # GIVEN
        payload = {
            "email": "nospecial@example.com",
            "password": "PasswordABCD1",
            "first_name": "Test",
            "last_name": "User",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN
        assert response.status_code == 422
        assert "special" in response.json()["detail"][0]["msg"].lower()

    def test_register_invalid_email_fails(self, client):
        """Registration with invalid email returns 422."""
        # GIVEN
        payload = {
            "email": "not-an-email",
            "password": PASSWORD,
            "first_name": "Bad",
            "last_name": "Email",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN
        assert response.status_code == 422


class TestLogin:
    """Tests for POST /api/v1/auth/login."""

    def test_login_returns_token(self, client):
        """Login with valid credentials returns JWT token."""
        # GIVEN: an activated user
        register_verified(client, "login@example.com", password=PASSWORD)

        # WHEN: login with OAuth2 form data
        response = client.post(
            "/api/v1/auth/login",
            data={"username": "login@example.com", "password": PASSWORD},
        )

        # THEN
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"

    def test_login_wrong_password_fails(self, client):
        """Login with incorrect password returns 401."""
        # GIVEN
        register_verified(client, "wrongpass@example.com", password="CorrectPass1!")

        # WHEN
        response = client.post(
            "/api/v1/auth/login",
            data={"username": "wrongpass@example.com", "password": "WrongPass999"},
        )

        # THEN
        assert response.status_code == 401
        assert response.json() == {
            "detail": "Incorrect email or password",
            "code": "invalid_credentials",
        }

    def test_login_nonexistent_user_fails(self, client):
        """Login with non-existent email returns 401."""
        # WHEN
        response = client.post(
            "/api/v1/auth/login",
            data={"username": "nobody@example.com", "password": "anypassword"},
        )

        # THEN: the same body as a wrong password, so the code reveals nothing about the account
        assert response.status_code == 401
        assert response.json() == {
            "detail": "Incorrect email or password",
            "code": "invalid_credentials",
        }

    def test_login_with_different_case_email_works(self, client):
        """Login works with email in different case than registered."""
        # GIVEN: register with mixed case
        register_verified(client, "CaseTest@Example.COM", password=PASSWORD)

        # WHEN: login with lowercase
        response = client.post(
            "/api/v1/auth/login",
            data={"username": "casetest@example.com", "password": PASSWORD},
        )

        # THEN
        assert response.status_code == 200
        assert "access_token" in response.json()

    def test_login_answer_carries_the_profile_me_returns(self, client):
        """The user in the login answer is exactly what GET /auth/me says for that session."""
        # GIVEN: a profile with a value that differs from the default
        register_verified(client, "answer@example.com", password=PASSWORD, first_name="Ada")
        credentials = {"username": "answer@example.com", "password": PASSWORD}
        first_token = client.post("/api/v1/auth/login", data=credentials).json()["access_token"]
        saved = client.put(
            "/api/v1/users/me",
            json={"assistant_objection": True},
            headers=auth_header(first_token),
        )
        assert saved.status_code == 200

        # WHEN
        login = client.post("/api/v1/auth/login", data=credentials)
        me = client.get("/api/v1/auth/me", headers=auth_header(login.json()["access_token"]))

        # THEN
        assert me.status_code == 200
        assert me.json()["assistant_objection"] is True
        assert login.json()["user"] == me.json()

    def test_login_answer_adds_only_the_user_to_the_tokens(self, client):
        """The login answer is the token answer plus the user, and nothing else."""
        # GIVEN
        register_verified(client, "keys@example.com", password=PASSWORD)

        # WHEN
        response = client.post(
            "/api/v1/auth/login",
            data={"username": "keys@example.com", "password": PASSWORD},
        )

        # THEN
        assert set(response.json()) == {
            "access_token",
            "refresh_token",
            "token_type",
            "expires_in",
            "user",
        }


class TestMe:
    """Tests for GET /api/v1/auth/me."""

    def test_me_returns_profile(self, client):
        """Authenticated request returns user profile."""
        # GIVEN
        register_verified(client, "me@example.com", password=PASSWORD, first_name="Me")
        login_response = client.post(
            "/api/v1/auth/login",
            data={"username": "me@example.com", "password": PASSWORD},
        )
        token = login_response.json()["access_token"]

        # WHEN
        response = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )

        # THEN
        assert response.status_code == 200
        data = response.json()
        assert data["email"] == "me@example.com"
        assert data["first_name"] == "Me"
        assert data["last_name"] == "User"

    def test_me_without_token_fails(self, client):
        """Request without token returns 401."""
        # WHEN
        response = client.get("/api/v1/auth/me")

        # THEN
        assert response.status_code == 401

    def test_me_with_invalid_token_fails(self, client):
        """Request with invalid token returns 401."""
        # WHEN
        response = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer invalid.token.here"},
        )

        # THEN
        assert response.status_code == 401

    def test_me_with_deleted_user_fails(self, client):
        """Request with valid token but deleted user returns 401."""
        # GIVEN: register, login, then delete user
        register_verified(client, "deleted@example.com", password=PASSWORD)
        login_response = client.post(
            "/api/v1/auth/login",
            data={"username": "deleted@example.com", "password": PASSWORD},
        )
        token = login_response.json()["access_token"]

        # Delete user directly from database
        from api.db.session import get_session

        session = next(client.app.dependency_overrides[get_session]())
        user = session.exec(select(User).where(User.email == "deleted@example.com")).first()
        session.delete(user)
        session.commit()

        # WHEN: try to use token for deleted user
        response = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )

        # THEN
        assert response.status_code == 401
        assert "Could not validate credentials" in response.json()["detail"]


class TestEmailValidation:
    """Tests for email ASCII validation."""

    def test_register_email_with_cyrillic_fails(self, client):
        """Registration with Cyrillic email returns 422."""
        # GIVEN
        payload = {
            "email": "тест@example.com",
            "password": PASSWORD,
            "first_name": "Test",
            "last_name": "User",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN
        assert response.status_code == 422
        assert "ascii" in response.json()["detail"][0]["msg"].lower()

    def test_register_email_ascii_succeeds(self, client):
        """Registration with ASCII email succeeds."""
        # GIVEN
        payload = {
            "email": "test.user+tag@example.com",
            "password": PASSWORD,
            "first_name": "Test",
            "last_name": "User",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN
        assert response.status_code == 202
        assert stored_accounts(client, "test.user+tag@example.com")


class TestNameValidation:
    """Tests for first_name and last_name validation."""

    def test_register_name_with_digits_fails(self, client):
        """Registration with digits in name returns 422."""
        # GIVEN
        payload = {
            "email": "digits@example.com",
            "password": PASSWORD,
            "first_name": "John123",
            "last_name": "Doe",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN
        assert response.status_code == 422
        assert "letters" in response.json()["detail"][0]["msg"].lower()

    def test_register_name_with_special_chars_fails(self, client):
        """Registration with special characters in name returns 422."""
        # GIVEN
        payload = {
            "email": "special@example.com",
            "password": PASSWORD,
            "first_name": "John@#$",
            "last_name": "Doe",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN
        assert response.status_code == 422

    def test_register_name_with_hyphen_succeeds(self, client):
        """Registration with hyphenated name succeeds."""
        # WHEN
        response = register(
            client, "hyphen@example.com", first_name="Jean-Pierre", last_name="Dupont"
        )

        # THEN
        assert response.status_code == 202
        assert stored_accounts(client, "hyphen@example.com")[0]["first_name"] == "Jean-Pierre"

    @pytest.mark.parametrize("name", ["O'Brien", "O\u2019Brien"], ids=["straight", "u2019"])
    def test_register_name_with_apostrophe_succeeds(self, client, name):
        """Registration with a straight or a typographic apostrophe stores the name as typed."""
        # WHEN
        response = register(client, "apostrophe@example.com", first_name=name, last_name="Smith")

        # THEN
        assert response.status_code == 202
        assert stored_accounts(client, "apostrophe@example.com")[0]["first_name"] == name

    def test_register_cyrillic_name_succeeds(self, client):
        """Registration with Cyrillic name succeeds."""
        # WHEN
        response = register(client, "cyrillic@example.com", first_name="Олег", last_name="Петров")

        # THEN
        assert response.status_code == 202
        stored = stored_accounts(client, "cyrillic@example.com")[0]
        assert stored["first_name"] == "Олег"
        assert stored["last_name"] == "Петров"

    def test_register_name_with_space_succeeds(self, client):
        """Registration with space in name succeeds."""
        # WHEN
        response = register(
            client, "space@example.com", first_name="Anna Maria", last_name="Kowalski"
        )

        # THEN
        assert response.status_code == 202
        assert stored_accounts(client, "space@example.com")[0]["first_name"] == "Anna Maria"

    def test_register_last_name_with_digits_fails(self, client):
        """Registration with digits in last name returns 422."""
        # GIVEN
        payload = {
            "email": "lastdigits@example.com",
            "password": PASSWORD,
            "first_name": "John",
            "last_name": "Doe123",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN
        assert response.status_code == 422

    def test_register_empty_last_name_fails(self, client):
        """Registration with empty last name returns 422."""
        # GIVEN
        payload = {
            "email": "emptylast@example.com",
            "password": PASSWORD,
            "first_name": "John",
            "last_name": "",
        }

        # WHEN
        response = client.post("/api/v1/auth/register", json=payload)

        # THEN
        assert response.status_code == 422


class TestProfileUpdate:
    """Tests for PUT /api/v1/users/me profile update validation."""

    def _get_auth_header(self, client) -> dict:
        """Register an activated user and log in, returning the auth header."""
        register_verified(client, "profile@example.com", password=PASSWORD, first_name="Profile")
        login = client.post(
            "/api/v1/auth/login",
            data={"username": "profile@example.com", "password": PASSWORD},
        )
        return {"Authorization": f"Bearer {login.json()['access_token']}"}

    def test_update_profile_name_with_digits_fails(self, client):
        """Profile update with digits in name returns 422."""
        # GIVEN
        headers = self._get_auth_header(client)

        # WHEN
        response = client.put(
            "/api/v1/users/me",
            json={"first_name": "John123"},
            headers=headers,
        )

        # THEN
        assert response.status_code == 422
        assert "letters" in response.json()["detail"][0]["msg"].lower()

    def test_update_profile_valid_name_succeeds(self, client):
        """Profile update with valid name succeeds."""
        # GIVEN
        headers = self._get_auth_header(client)

        # WHEN
        response = client.put(
            "/api/v1/users/me",
            json={"first_name": "Jean-Pierre", "last_name": "O'Connor"},
            headers=headers,
        )

        # THEN
        assert response.status_code == 200
        assert response.json()["first_name"] == "Jean-Pierre"
        assert response.json()["last_name"] == "O'Connor"

    def test_update_profile_cyrillic_name_succeeds(self, client):
        """Profile update with Cyrillic name succeeds."""
        # GIVEN
        headers = self._get_auth_header(client)

        # WHEN
        response = client.put(
            "/api/v1/users/me",
            json={"first_name": "Алексей"},
            headers=headers,
        )

        # THEN
        assert response.status_code == 200
        assert response.json()["first_name"] == "Алексей"

    def test_update_profile_empty_last_name_is_ignored(self, client):
        """Profile update with empty last name doesn't change it."""
        # GIVEN
        headers = self._get_auth_header(client)

        # WHEN
        response = client.put(
            "/api/v1/users/me",
            json={"last_name": ""},
            headers=headers,
        )

        # THEN: empty string converted to None means "no update"
        assert response.status_code == 200
        assert response.json()["last_name"] == "User"  # unchanged

    def test_update_profile_empty_first_name_is_ignored(self, client):
        """Profile update with empty first name doesn't change it."""
        # GIVEN
        headers = self._get_auth_header(client)

        # WHEN
        response = client.put(
            "/api/v1/users/me",
            json={"first_name": ""},
            headers=headers,
        )

        # THEN: empty string converted to None means "no update"
        assert response.status_code == 200
        assert response.json()["first_name"] == "Profile"  # unchanged


class TestPasswordChange:
    """Tests for PUT /api/v1/users/me/password validation."""

    OLD_PASSWORD = "OldSecure123!"

    def _get_auth_header(self, client) -> dict:
        """Register an activated user and log in, returning the auth header."""
        register_verified(client, "pwchange@example.com", password=self.OLD_PASSWORD)
        login = client.post(
            "/api/v1/auth/login",
            data={"username": "pwchange@example.com", "password": self.OLD_PASSWORD},
        )
        return {"Authorization": f"Bearer {login.json()['access_token']}"}

    def test_change_password_without_uppercase_fails(self, client):
        """Password change without uppercase letter returns 422."""
        # GIVEN
        headers = self._get_auth_header(client)

        # WHEN
        response = client.put(
            "/api/v1/users/me/password",
            json={"current_password": self.OLD_PASSWORD, "new_password": "newpassword1!"},
            headers=headers,
        )

        # THEN
        assert response.status_code == 422
        assert "uppercase" in response.json()["detail"][0]["msg"].lower()

    def test_change_password_without_lowercase_fails(self, client):
        """Password change without lowercase letter returns 422."""
        # GIVEN
        headers = self._get_auth_header(client)

        # WHEN
        response = client.put(
            "/api/v1/users/me/password",
            json={"current_password": self.OLD_PASSWORD, "new_password": "NEWPASSWORD1!"},
            headers=headers,
        )

        # THEN
        assert response.status_code == 422
        assert "lowercase" in response.json()["detail"][0]["msg"].lower()

    def test_change_password_without_digit_fails(self, client):
        """Password change without digit returns 422."""
        # GIVEN
        headers = self._get_auth_header(client)

        # WHEN
        response = client.put(
            "/api/v1/users/me/password",
            json={"current_password": self.OLD_PASSWORD, "new_password": "NewPasswordAB!"},
            headers=headers,
        )

        # THEN
        assert response.status_code == 422
        assert "digit" in response.json()["detail"][0]["msg"].lower()

    def test_change_password_without_special_char_fails(self, client):
        """Password change without special character returns 422."""
        # GIVEN
        headers = self._get_auth_header(client)

        # WHEN
        response = client.put(
            "/api/v1/users/me/password",
            json={"current_password": self.OLD_PASSWORD, "new_password": "NewPassword123"},
            headers=headers,
        )

        # THEN
        assert response.status_code == 422
        assert "special" in response.json()["detail"][0]["msg"].lower()

    def test_change_password_valid_succeeds(self, client):
        """Password change with valid password succeeds."""
        # GIVEN
        headers = self._get_auth_header(client)

        # WHEN
        response = client.put(
            "/api/v1/users/me/password",
            json={"current_password": self.OLD_PASSWORD, "new_password": "NewSecure456!"},
            headers=headers,
        )

        # THEN
        assert response.status_code == 204


class TestRefreshToken:
    """Tests for POST /api/v1/auth/refresh."""

    def test_refresh_returns_new_access_token(self, client):
        """Refresh with valid refresh token returns new access token."""
        # GIVEN
        register_verified(client, "refresh@example.com", password=PASSWORD)
        login_response = client.post(
            "/api/v1/auth/login",
            data={"username": "refresh@example.com", "password": PASSWORD},
        )
        refresh_token = login_response.json()["refresh_token"]

        # WHEN
        response = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": refresh_token},
        )

        # THEN
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["refresh_token"]  # rotation returns a fresh refresh token
        assert data["expires_in"] > 0

    def test_refresh_answer_carries_no_user(self, client):
        """Only a sign-in hands out the profile; a rotation hands out tokens alone."""
        # GIVEN
        register_verified(client, "tokensonly@example.com", password=PASSWORD)
        login_response = client.post(
            "/api/v1/auth/login",
            data={"username": "tokensonly@example.com", "password": PASSWORD},
        )

        # WHEN
        response = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": login_response.json()["refresh_token"]},
        )

        # THEN
        assert response.status_code == 200
        assert set(response.json()) == {"access_token", "refresh_token", "token_type", "expires_in"}

    def test_refresh_rotates_and_reuse_revokes_the_family(self, client):
        """Refresh rotates the pair; reusing the old token revokes the whole family."""
        # GIVEN
        register_verified(client, "rotate@example.com", password=PASSWORD)
        login = client.post(
            "/api/v1/auth/login",
            data={"username": "rotate@example.com", "password": PASSWORD},
        )
        old_refresh = login.json()["refresh_token"]

        # WHEN: first refresh returns a fresh pair
        first = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
        assert first.status_code == 200
        new_refresh = first.json()["refresh_token"]
        assert new_refresh and new_refresh != old_refresh

        # THEN: reusing the old refresh token is rejected and revokes the whole family
        reused = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
        assert reused.status_code == 401

        # AND: reuse detection revoked the session, so the rotated token also stops working
        again = client.post("/api/v1/auth/refresh", json={"refresh_token": new_refresh})
        assert again.status_code == 401

    def test_refresh_with_invalid_token_fails(self, client):
        """Refresh with invalid token returns 401."""
        # WHEN
        response = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": "invalid.refresh.token"},
        )

        # THEN
        assert response.status_code == 401

    def test_refresh_with_access_token_fails(self, client):
        """Refresh with access token (wrong type) returns 401."""
        # GIVEN
        register_verified(client, "wrongtype@example.com", password=PASSWORD)
        login_response = client.post(
            "/api/v1/auth/login",
            data={"username": "wrongtype@example.com", "password": PASSWORD},
        )
        access_token = login_response.json()["access_token"]

        # WHEN: try to use access token as refresh token
        response = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": access_token},
        )

        # THEN
        assert response.status_code == 401


class TestLoginLockout:
    """Repeated failed logins lock the account for a cooldown."""

    def test_locks_account_after_repeated_failures(self, client):
        """After too many wrong-password attempts, further logins return 429."""
        from api.auth.login_throttle import InMemoryLoginThrottle, get_login_throttle

        throttle = InMemoryLoginThrottle(max_failures=3, window_seconds=3600)
        client.app.dependency_overrides[get_login_throttle] = lambda: throttle
        try:
            register_verified(client, "lockout@example.com", password=PASSWORD)
            # GIVEN three failed attempts, each rejected with 401
            for _ in range(3):
                failed = client.post(
                    "/api/v1/auth/login",
                    data={"username": "lockout@example.com", "password": "WrongPass999!"},
                )
                assert failed.status_code == 401

            # WHEN a fourth attempt is made, even with the correct password
            locked = client.post(
                "/api/v1/auth/login",
                data={"username": "lockout@example.com", "password": PASSWORD},
            )

            # THEN the account is locked out
            assert locked.status_code == 429
        finally:
            client.app.dependency_overrides.pop(get_login_throttle, None)


class TestLoginStoreUnavailable:
    """Login fails cleanly with 503 when the session store is down, never a raw 500."""

    def test_login_returns_503_when_session_store_is_down(self, client):
        """A RevocationStoreError while starting the session becomes a clean 503."""
        from unittest.mock import MagicMock

        from api.auth.revocation_store import RevocationStoreError, get_revocation_store

        register_verified(client, "storedown@example.com", password=PASSWORD)
        broken = MagicMock()
        broken.start_session.side_effect = RevocationStoreError("redis down")
        client.app.dependency_overrides[get_revocation_store] = lambda: broken
        try:
            response = client.post(
                "/api/v1/auth/login",
                data={"username": "storedown@example.com", "password": PASSWORD},
            )
            assert response.status_code == 503
        finally:
            client.app.dependency_overrides.pop(get_revocation_store, None)


class TestLogout:
    """Tests for POST /api/v1/auth/logout."""

    def test_logout_revokes_token(self, client):
        """Logout revokes the current token."""
        # GIVEN
        register_verified(client, "logout@example.com", password=PASSWORD)
        login_response = client.post(
            "/api/v1/auth/login",
            data={"username": "logout@example.com", "password": PASSWORD},
        )
        access_token = login_response.json()["access_token"]
        headers = {"Authorization": f"Bearer {access_token}"}

        # WHEN
        response = client.post("/api/v1/auth/logout", headers=headers)

        # THEN
        assert response.status_code == 204

        # AND: token should no longer work
        me_response = client.get("/api/v1/auth/me", headers=headers)
        assert me_response.status_code == 401

    def test_logout_without_token_fails(self, client):
        """Logout without token returns 401."""
        # WHEN
        response = client.post("/api/v1/auth/logout")

        # THEN
        assert response.status_code == 401

    def test_refresh_after_logout_fails(self, client):
        """Refresh token cannot be used after logout."""
        # GIVEN
        register_verified(client, "logoutrefresh@example.com", password=PASSWORD)
        login_response = client.post(
            "/api/v1/auth/login",
            data={"username": "logoutrefresh@example.com", "password": PASSWORD},
        )
        tokens = login_response.json()
        access_token = tokens["access_token"]
        refresh_token = tokens["refresh_token"]
        headers = {"Authorization": f"Bearer {access_token}"}

        # WHEN
        client.post("/api/v1/auth/logout", headers=headers)

        # THEN: refresh token should no longer work
        refresh_response = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": refresh_token},
        )
        assert refresh_response.status_code == 401


class TestCookieAuth:
    """Login issues session cookies; the cookie authenticates and CSRF guards mutations."""

    PASSWORD = "SecurePass123!"

    def _register_and_login(self, cookie_client, email="cookie@example.com"):
        """Register an activated user and log in, leaving the cookies in the client jar."""
        register_verified(cookie_client, email, password=self.PASSWORD, first_name="Cookie")
        return cookie_client.post(
            "/api/v1/auth/login",
            data={"username": email, "password": self.PASSWORD},
        )

    def _csrf_header(self, cookie_client):
        """Echo the readable csrf_token cookie back as the X-CSRF-Token header."""
        return {"X-CSRF-Token": cookie_client.cookies.get(CSRF_COOKIE)}

    def test_login_sets_httponly_session_cookies(self, cookie_client):
        """Login sets access/refresh/csrf cookies; token cookies are HttpOnly + SameSite=Strict."""
        resp = self._register_and_login(cookie_client)

        assert resp.status_code == 200
        assert ACCESS_COOKIE in resp.cookies
        assert REFRESH_COOKIE in resp.cookies
        assert CSRF_COOKIE in resp.cookies
        raw = " ".join(resp.headers.get_list("set-cookie")).lower()
        assert "httponly" in raw
        assert "samesite=strict" in raw

    def test_access_cookie_authenticates_without_bearer(self, cookie_client):
        """A request carrying only the session cookie (no Authorization header) authenticates."""
        self._register_and_login(cookie_client)  # the jar now holds the session cookies

        resp = cookie_client.get("/api/v1/auth/me")

        assert resp.status_code == 200
        assert resp.json()["email"] == "cookie@example.com"

    def test_logout_with_csrf_clears_cookies(self, cookie_client):
        """A logout carrying the CSRF header succeeds and clears the session cookies."""
        self._register_and_login(cookie_client)

        resp = cookie_client.post("/api/v1/auth/logout", headers=self._csrf_header(cookie_client))

        assert resp.status_code == 204
        raw = " ".join(resp.headers.get_list("set-cookie")).lower()
        assert f"{ACCESS_COOKIE.lower()}=" in raw

    def test_cookie_mutation_without_csrf_header_is_rejected(self, cookie_client):
        """A cookie-authenticated mutation without the CSRF header is rejected with 403."""
        self._register_and_login(cookie_client)

        resp = cookie_client.post("/api/v1/auth/logout")

        assert resp.status_code == 403
        assert resp.json()["code"] == "csrf_invalid"

    def test_cookie_mutation_with_wrong_csrf_header_is_rejected(self, cookie_client):
        """A cookie-authenticated mutation with a mismatched CSRF token is rejected with 403."""
        self._register_and_login(cookie_client)

        resp = cookie_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "wrong"})

        assert resp.status_code == 403
        assert resp.json()["code"] == "csrf_invalid"

    def test_cookie_mutation_with_high_byte_csrf_header_is_rejected(self, cookie_client):
        """A CSRF header carrying bytes above ASCII is rejected with 403, not a 500.

        Sent as raw bytes because that is how it arrives on the wire; Starlette decodes
        the header as latin-1, yielding a non-ASCII str. compare_digest raises TypeError
        on such a str, which would turn a junk header into a 500.
        """
        self._register_and_login(cookie_client)

        resp = cookie_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": b"wr\xc3\xb8ng"})

        assert resp.status_code == 403

    def test_refresh_via_cookie_without_body(self, cookie_client):
        """The SPA refreshes using only the refresh cookie (no body) plus the CSRF header."""
        self._register_and_login(cookie_client)

        resp = cookie_client.post("/api/v1/auth/refresh", headers=self._csrf_header(cookie_client))

        assert resp.status_code == 200
        assert resp.json()["access_token"]

    def test_refresh_without_cookie_or_body_is_unauthorized(self, client):
        """A refresh with neither the refresh cookie nor a body token is rejected with 401."""
        resp = client.post("/api/v1/auth/refresh")

        assert resp.status_code == 401

    def test_login_is_csrf_exempt_with_stale_cookie(self, cookie_client):
        """Re-login succeeds despite a stale csrf_token cookie and no header (post-revocation)."""
        self._register_and_login(cookie_client)
        # A revoked session can leave a stale csrf cookie behind with no matching header; the
        # login endpoint must still let the user re-authenticate rather than answer 403.
        cookie_client.cookies.set(CSRF_COOKIE, "stale-value")

        resp = cookie_client.post(
            "/api/v1/auth/login",
            data={"username": "cookie@example.com", "password": self.PASSWORD},
        )

        assert resp.status_code == 200


class TestCsrfTokenHeader:
    """The CSRF token also travels as a response header, for an SPA on another host.

    Every deployed environment serves the SPA and the API from separate hosts, and the
    csrf_token cookie carries no Domain attribute, so it belongs to the API host alone:
    the browser keeps sending it, while document.cookie hides it from the app. Reading
    the cookie is therefore not something the SPA can do, and without another copy of the
    value it cannot produce the X-CSRF-Token header logout requires. These tests pin the
    header path end to end, never touching the cookie jar for the value.
    """

    PASSWORD = "SecurePass123!"

    def _login(self, cookie_client, email):
        """Register an activated user and log in, leaving the cookies in the client jar."""
        register_verified(cookie_client, email, password=self.PASSWORD)
        return cookie_client.post(
            "/api/v1/auth/login",
            data={"username": email, "password": self.PASSWORD},
        )

    def test_login_returns_the_token_it_just_set(self, cookie_client):
        """The login response header carries the same value as the cookie it sets."""
        resp = self._login(cookie_client, "csrflogin@example.com")

        assert resp.status_code == 200
        assert resp.headers["X-CSRF-Token"] == cookie_client.cookies.get(CSRF_COOKIE)

    def test_refresh_keeps_the_token_within_one_session(self, cookie_client):
        """A refresh stays in the same rotation family, so the token does not move.

        The token is derived from the session id, and a refresh continues the session
        rather than starting one. A client holding the value from login therefore keeps a
        working token across refreshes instead of silently sending a superseded one.
        """
        issued = self._login(cookie_client, "csrfrefresh@example.com").headers["X-CSRF-Token"]

        resp = cookie_client.post("/api/v1/auth/refresh")

        assert resp.status_code == 200
        assert resp.headers["X-CSRF-Token"] == issued
        assert resp.headers["X-CSRF-Token"] == cookie_client.cookies.get(CSRF_COOKIE)

    def test_a_new_login_starts_a_new_token(self, cookie_client):
        """A fresh login starts a new session family, so its token differs from the last."""
        first = self._login(cookie_client, "csrfrelogin@example.com").headers["X-CSRF-Token"]

        second = cookie_client.post(
            "/api/v1/auth/login",
            data={"username": "csrfrelogin@example.com", "password": self.PASSWORD},
        ).headers["X-CSRF-Token"]

        assert second != first

    def test_profile_reports_the_token_for_the_session(self, cookie_client):
        """The session probe is how the SPA picks the token back up after a page reload."""
        self._login(cookie_client, "csrfme@example.com")

        resp = cookie_client.get("/api/v1/auth/me")

        assert resp.status_code == 200
        assert resp.headers["X-CSRF-Token"] == cookie_client.cookies.get(CSRF_COOKIE)

    def test_profile_omits_the_header_for_a_bearer_client(self, client):
        """No CSRF cookie on the request, no header on the response."""
        token = register_and_login(client, "csrfbearer@example.com")

        resp = client.get("/api/v1/auth/me", headers=auth_header(token))

        assert resp.status_code == 200
        assert "X-CSRF-Token" not in resp.headers

    def test_logout_succeeds_on_the_header_value_alone(self, cookie_client):
        """The deployed shape: the token comes from the response, never from the cookie.

        The browser still sends the cookie, which is what arms the double-submit check;
        the client only ever sees the value the API handed back.
        """
        issued = self._login(cookie_client, "csrfsplit@example.com").headers["X-CSRF-Token"]

        resp = cookie_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": issued})

        assert resp.status_code == 204

    def test_profile_ignores_a_planted_cookie(self, cookie_client):
        """A CSRF cookie the caller wrote does not decide what the probe reports.

        This is the shape of the subdomain attack: a page on a sibling becomify.app host
        is same-site with the API and can set a cookie for the whole registrable domain,
        shadowing ours. If the probe handed that value back, the SPA would send it on
        every mutation and be refused. The value sent below also carries a newline once
        Starlette applies its RFC 2109 unescape. uvicorn writes response headers without
        validating them, so echoing it would have split the response outright.
        """
        issued = self._login(cookie_client, "csrfjunk@example.com").headers["X-CSRF-Token"]
        cookie_client.cookies.set(CSRF_COOKIE, '"\\012X-Injected: 1"')

        resp = cookie_client.get("/api/v1/auth/me")

        assert resp.status_code == 200
        assert resp.headers["X-CSRF-Token"] == issued
        assert "X-Injected" not in resp.headers

    def test_a_planted_cookie_and_matching_header_are_refused(self, cookie_client):
        """Cookie and header agreeing is not enough; both must match the session's token.

        The attack a plain double-submit check loses to: whoever can write cookies for
        this host plants a value they know and echoes it in the header, and the two sides
        of the comparison agree. Here the server derives the expected value from the
        session instead, so the planted pair matches nothing.
        """
        self._login(cookie_client, "csrfplanted@example.com")
        cookie_client.cookies.set(CSRF_COOKIE, "planted-value")

        resp = cookie_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "planted-value"})

        assert resp.status_code == 403

    def test_another_sessions_token_is_refused(self, cookie_client, client):
        """A token minted for a different session does not authorise this one.

        Closes the second half of the same attack: rather than inventing a value, the
        attacker presents a real token issued to a session they legitimately hold.
        """
        stolen = self._login(client, "csrfother@example.com").headers["X-CSRF-Token"]
        self._login(cookie_client, "csrfvictim@example.com")

        resp = cookie_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": stolen})

        assert resp.status_code == 403

    def test_deleting_the_cookie_does_not_disable_the_check(self, cookie_client):
        """Dropping the CSRF cookie no longer waives the check.

        The old comparison armed itself on the cookie's presence, so a request that
        simply arrived without it sailed through. The check now keys on the session
        cookie, which is the one the browser sends whether the attacker likes it or not.
        """
        self._login(cookie_client, "csrfdropped@example.com")
        cookie_client.cookies.delete(CSRF_COOKIE)

        resp = cookie_client.post("/api/v1/auth/logout")

        assert resp.status_code == 403
