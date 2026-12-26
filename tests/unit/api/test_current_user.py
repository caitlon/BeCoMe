"""Unit tests for authentication dependencies."""

import asyncio
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.auth.cookies import ACCESS_COOKIE
from api.auth.jwt import ALGORITHM, create_access_token, revoke_token
from api.auth.revocation_store import InMemoryRevocationStore
from api.config import get_settings
from api.current_user import AccessToken, get_current_token_payload, get_current_user
from api.db.models import User
from api.observability.logging_context import get_user_id
from api.services.user_cache import InMemoryUserCache


@pytest.fixture
def store() -> InMemoryRevocationStore:
    """Provide a fresh in-memory revocation store per test."""
    return InMemoryRevocationStore()


@pytest.fixture
def cache() -> InMemoryUserCache:
    """Provide a fresh, empty in-memory user cache per test."""
    return InMemoryUserCache()


def _stored_user(user_id: UUID) -> User:
    """The row the user service loads, with every field the cache snapshot takes."""
    return User(
        id=user_id, email="a@example.com", hashed_password="hash", first_name="A", last_name="B"
    )


class TestGetCurrentUser:
    """Tests for get_current_user dependency."""

    def test_returns_user_for_valid_token(self, store, cache):
        """Valid token returns corresponding user."""
        # GIVEN
        user_id = uuid4()
        token = create_access_token(user_id)
        mock_session = MagicMock()
        user = _stored_user(user_id)

        # WHEN
        with patch("api.current_user.UserService") as mock_service_class:
            mock_service = MagicMock()
            mock_service.get_by_id.return_value = user
            mock_service_class.return_value = mock_service

            result = asyncio.run(get_current_user(token, mock_session, store, cache))

        # THEN
        assert result is user
        mock_service.get_by_id.assert_called_once_with(user_id)

    def test_binds_user_id_to_logging_context(self, store, cache):
        """A successful resolution binds the acting user ID to the context."""
        # GIVEN
        user_id = uuid4()
        token = create_access_token(user_id)
        mock_session = MagicMock()
        user = _stored_user(user_id)

        async def resolve_then_read() -> str | None:
            with patch("api.current_user.UserService") as mock_service_class:
                mock_service = MagicMock()
                mock_service.get_by_id.return_value = user
                mock_service_class.return_value = mock_service
                await get_current_user(token, mock_session, store, cache)
            return get_user_id()

        # WHEN
        bound = asyncio.run(resolve_then_read())

        # THEN
        assert bound == str(user_id)

    def test_raises_401_for_invalid_token(self, store, cache):
        """Invalid token raises HTTPException 401."""
        # GIVEN
        invalid_token = "invalid.token.here"
        mock_session = MagicMock()

        # WHEN/THEN
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(get_current_user(invalid_token, mock_session, store, cache))

        assert exc_info.value.status_code == 401
        assert "Could not validate credentials" in exc_info.value.detail

    def test_raises_401_for_nonexistent_user(self, store, cache):
        """Valid token but non-existent user raises HTTPException 401."""
        # GIVEN
        user_id = uuid4()
        token = create_access_token(user_id)
        mock_session = MagicMock()

        # WHEN
        with patch("api.current_user.UserService") as mock_service_class:
            mock_service = MagicMock()
            mock_service.get_by_id.return_value = None  # User not found
            mock_service_class.return_value = mock_service

            # THEN
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(get_current_user(token, mock_session, store, cache))

        assert exc_info.value.status_code == 401
        assert "Could not validate credentials" in exc_info.value.detail

    def test_raises_401_for_revoked_token(self, store, cache):
        """Revoked token raises HTTPException 401."""
        # GIVEN
        user_id = uuid4()
        token = create_access_token(user_id)
        mock_session = MagicMock()

        # Extract JTI and revoke
        settings = get_settings()
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
        revoke_token(payload["jti"], store)

        # WHEN/THEN
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(get_current_user(token, mock_session, store, cache))

        assert exc_info.value.status_code == 401


class TestGetCurrentTokenPayload:
    """Tests for get_current_token_payload dependency."""

    def test_returns_payload_for_valid_token(self, store):
        """Valid token returns TokenPayload."""
        # GIVEN
        user_id = uuid4()
        token = create_access_token(user_id)

        # WHEN
        payload = get_current_token_payload(token, store)

        # THEN
        assert payload.user_id == user_id
        assert payload.jti is not None

    def test_raises_401_for_invalid_token(self, store):
        """Invalid token raises HTTPException 401."""
        # GIVEN
        invalid_token = "invalid.token.here"

        # WHEN/THEN
        with pytest.raises(HTTPException) as exc_info:
            get_current_token_payload(invalid_token, store)

        assert exc_info.value.status_code == 401
        assert "Could not validate credentials" in exc_info.value.detail

    def test_raises_401_for_malformed_token(self, store):
        """Malformed token raises HTTPException 401."""
        # GIVEN
        malformed_token = "not-a-jwt"

        # WHEN/THEN
        with pytest.raises(HTTPException) as exc_info:
            get_current_token_payload(malformed_token, store)

        assert exc_info.value.status_code == 401

    def test_raises_401_for_revoked_token(self, store):
        """Revoked token raises HTTPException 401."""
        # GIVEN
        user_id = uuid4()
        token = create_access_token(user_id)

        # Extract JTI and revoke
        settings = get_settings()
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
        revoke_token(payload["jti"], store)

        # WHEN/THEN
        with pytest.raises(HTTPException) as exc_info:
            get_current_token_payload(token, store)

        assert exc_info.value.status_code == 401


class TestAccessTokenDependency:
    """AccessToken is the public name of the token CurrentUser validates."""

    @staticmethod
    def _client() -> TestClient:
        app = FastAPI()

        @app.get("/token")
        def read_token(token: AccessToken) -> dict[str, str]:
            return {"token": token}

        return TestClient(app, base_url="https://testserver")

    def test_reads_the_bearer_header(self):
        """
        GIVEN a request with only a bearer token
        WHEN a route asks for the access token
        THEN it is that token
        """
        response = self._client().get("/token", headers={"Authorization": "Bearer from-header"})

        assert response.json() == {"token": "from-header"}

    def test_the_session_cookie_comes_before_the_bearer_header(self):
        """
        GIVEN a request with a session cookie and a different bearer token
        WHEN a route asks for the access token
        THEN it is the cookie's, the same choice CurrentUser makes
        """
        client = self._client()
        client.cookies.set(ACCESS_COOKIE, "from-cookie")

        response = client.get("/token", headers={"Authorization": "Bearer from-header"})

        assert response.json() == {"token": "from-cookie"}

    def test_a_request_with_neither_is_401(self):
        """
        GIVEN a request with no cookie and no bearer token
        WHEN a route asks for the access token
        THEN the answer is 401
        """
        assert self._client().get("/token").status_code == 401
