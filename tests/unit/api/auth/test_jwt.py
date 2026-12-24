"""Unit tests for JWT token creation and validation."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest

from api.auth.jwt import (
    ALGORITHM,
    TokenError,
    TokenPair,
    create_access_token,
    create_refresh_token,
    create_token_pair,
    decode_access_token,
    decode_refresh_token,
    decode_token,
    revoke_token,
    session_id_from_access_token,
)
from api.auth.revocation_store import InMemoryRevocationStore, RevocationStoreError
from api.config import get_settings
from tests.shared.helpers import mock_datetime_offset


@pytest.fixture
def store() -> InMemoryRevocationStore:
    """Provide a fresh in-memory revocation store per test."""
    return InMemoryRevocationStore()


class TestCreateAccessToken:
    """Tests for create_access_token function."""

    def test_creates_valid_token(self):
        """Token creation returns a non-empty string."""
        # GIVEN
        user_id = uuid4()

        # WHEN
        token = create_access_token(user_id)

        # THEN
        assert isinstance(token, str)
        assert len(token) > 0

    def test_token_contains_three_parts(self):
        """JWT token has header.payload.signature format."""
        # GIVEN
        user_id = uuid4()

        # WHEN
        token = create_access_token(user_id)

        # THEN
        parts = token.split(".")
        assert len(parts) == 3


class TestDecodeAccessToken:
    """Tests for decode_access_token function."""

    def test_decodes_valid_token(self, store):
        """Valid token returns correct user_id."""
        # GIVEN
        user_id = uuid4()
        token = create_access_token(user_id)

        # WHEN
        decoded_id = decode_access_token(token, store)

        # THEN
        assert decoded_id == user_id

    def test_invalid_token_raises_error(self, store):
        """Invalid token string raises TokenError."""
        # GIVEN
        invalid_token = "invalid.token.string"

        # WHEN/THEN
        with pytest.raises(TokenError, match="Invalid or expired token"):
            decode_access_token(invalid_token, store)

    def test_malformed_token_raises_error(self, store):
        """Malformed token raises TokenError."""
        # GIVEN
        malformed_token = "not-a-jwt"

        # WHEN/THEN
        with pytest.raises(TokenError, match="Invalid or expired token"):
            decode_access_token(malformed_token, store)

    def test_expired_token_raises_error(self, store):
        """Expired token raises TokenError."""
        # GIVEN
        user_id = uuid4()

        # Create token that expired in the past
        with mock_datetime_offset("api.auth.jwt.datetime", timedelta(hours=48)):
            token = create_access_token(user_id)

        # WHEN/THEN
        with pytest.raises(TokenError, match="Invalid or expired token"):
            decode_access_token(token, store)

    def test_token_with_invalid_uuid_raises_error(self, store):
        """Token with invalid UUID in sub claim raises TokenError."""
        from api.config import get_settings

        # GIVEN
        settings = get_settings()
        payload = {
            "sub": "not-a-valid-uuid",
            "exp": datetime.now(UTC) + timedelta(hours=1),
            "iat": datetime.now(UTC),
            "jti": "test-jti-123",
            "type": "access",
        }
        token = jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)

        # WHEN/THEN
        with pytest.raises(TokenError, match="Invalid user ID in token"):
            decode_access_token(token, store)

    def test_token_with_wrong_type_raises_error(self, store):
        """Token with wrong type claim raises TokenError."""
        from api.config import get_settings

        # GIVEN
        settings = get_settings()
        user_id = uuid4()
        payload = {
            "sub": str(user_id),
            "exp": datetime.now(UTC) + timedelta(hours=1),
            "iat": datetime.now(UTC),
            "jti": "test-jti-789",
            "type": "refresh",  # Wrong type
        }
        token = jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)

        # WHEN/THEN
        with pytest.raises(TokenError, match="Invalid token type"):
            decode_access_token(token, store)

    def test_token_without_sub_raises_error(self, store):
        """Token missing sub claim raises TokenError."""
        from api.config import get_settings

        # GIVEN
        settings = get_settings()
        payload = {
            "exp": datetime.now(UTC) + timedelta(hours=1),
            "iat": datetime.now(UTC),
            "jti": "test-jti-456",
            "type": "access",
        }
        token = jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)

        # WHEN/THEN
        with pytest.raises(TokenError, match="Missing user ID in token"):
            decode_access_token(token, store)

    def test_token_without_jti_raises_error(self, store):
        """Token missing jti claim raises TokenError."""
        from api.config import get_settings

        # GIVEN
        settings = get_settings()
        user_id = uuid4()
        payload = {
            "sub": str(user_id),
            "exp": datetime.now(UTC) + timedelta(hours=1),
            "iat": datetime.now(UTC),
            "type": "access",
            # No jti
        }
        token = jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)

        # WHEN/THEN
        with pytest.raises(TokenError, match="Missing token ID"):
            decode_access_token(token, store)

    def test_token_without_exp_raises_error(self, store):
        """Token missing exp claim raises TokenError."""
        from api.config import get_settings

        # GIVEN
        settings = get_settings()
        user_id = uuid4()
        payload = {
            "sub": str(user_id),
            "iat": datetime.now(UTC),
            "jti": "test-jti-no-exp",
            "type": "access",
            # No exp
        }
        token = jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)

        # WHEN/THEN: PyJWT raises InvalidTokenError for missing exp due to require=["exp"]
        with pytest.raises(TokenError, match="Invalid or expired token"):
            decode_access_token(token, store)


class TestCreateRefreshToken:
    """Tests for create_refresh_token function."""

    def test_creates_valid_refresh_token(self):
        """Refresh token creation returns a non-empty string and jti."""
        # GIVEN
        user_id = uuid4()

        # WHEN
        token, jti = create_refresh_token(user_id)

        # THEN
        assert isinstance(token, str)
        assert len(token) > 0
        assert isinstance(jti, str)
        assert len(jti) > 0

    def test_returns_tuple_with_jti(self):
        """Refresh token returns tuple of (token, jti)."""
        # GIVEN
        user_id = uuid4()

        # WHEN
        result = create_refresh_token(user_id)

        # THEN
        assert isinstance(result, tuple)
        assert len(result) == 2

    def test_token_has_correct_type_claim(self):
        """Refresh token has 'refresh' type in payload."""
        from api.config import get_settings

        # GIVEN
        user_id = uuid4()
        settings = get_settings()

        # WHEN
        token, _ = create_refresh_token(user_id)

        # THEN
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[ALGORITHM],
            options={"verify_exp": False},
        )
        assert payload["type"] == "refresh"

    def test_token_contains_user_id(self):
        """Refresh token contains correct user_id in sub claim."""
        from api.config import get_settings

        # GIVEN
        user_id = uuid4()
        settings = get_settings()

        # WHEN
        token, _ = create_refresh_token(user_id)

        # THEN
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[ALGORITHM],
            options={"verify_exp": False},
        )
        assert payload["sub"] == str(user_id)


class TestCreateTokenPair:
    """Tests for create_token_pair function."""

    def test_creates_both_tokens(self):
        """Token pair contains both access and refresh tokens."""
        # GIVEN
        user_id = uuid4()

        # WHEN
        pair = create_token_pair(user_id)

        # THEN
        assert pair.access_token is not None
        assert pair.refresh_token is not None
        assert len(pair.access_token) > 0
        assert len(pair.refresh_token) > 0

    def test_tokens_share_same_jti(self):
        """Access and refresh tokens share the same JTI."""
        from api.config import get_settings

        # GIVEN
        user_id = uuid4()
        settings = get_settings()

        # WHEN
        pair = create_token_pair(user_id)

        # THEN
        access_payload = jwt.decode(
            pair.access_token,
            settings.secret_key,
            algorithms=[ALGORITHM],
            options={"verify_exp": False},
        )
        refresh_payload = jwt.decode(
            pair.refresh_token,
            settings.secret_key,
            algorithms=[ALGORITHM],
            options={"verify_exp": False},
        )
        assert access_payload["jti"] == refresh_payload["jti"]

    def test_expires_in_matches_settings(self):
        """Token pair expires_in matches access token settings."""
        from api.config import get_settings

        # GIVEN
        user_id = uuid4()
        settings = get_settings()

        # WHEN
        pair = create_token_pair(user_id)

        # THEN
        expected_seconds = settings.access_token_expire_minutes * 60
        assert pair.expires_in == expected_seconds


class TestSessionBinding:
    """Tokens carry a session id (sid) so a reused refresh token can be contained."""

    def test_pair_shares_a_session_id(self):
        """Access and refresh in a pair carry the same sid, exposed on the pair."""
        from api.config import get_settings

        pair = create_token_pair(uuid4())
        settings = get_settings()
        access = jwt.decode(
            pair.access_token,
            settings.secret_key,
            algorithms=[ALGORITHM],
            options={"verify_exp": False},
        )
        refresh = jwt.decode(
            pair.refresh_token,
            settings.secret_key,
            algorithms=[ALGORITHM],
            options={"verify_exp": False},
        )
        assert pair.sid
        assert access["sid"] == refresh["sid"] == pair.sid

    def test_pair_exposes_its_jti(self):
        """The pair exposes the shared jti so the caller can seed the session."""
        from api.config import get_settings

        pair = create_token_pair(uuid4())
        settings = get_settings()
        refresh = jwt.decode(
            pair.refresh_token,
            settings.secret_key,
            algorithms=[ALGORITHM],
            options={"verify_exp": False},
        )
        assert pair.jti
        assert refresh["jti"] == pair.jti

    def test_decode_rejects_a_revoked_session(self, store):
        """A token whose session was revoked is rejected."""
        pair = create_token_pair(uuid4())
        store.revoke_session(pair.sid, 3600)
        with pytest.raises(TokenError, match="revoked"):
            decode_access_token(pair.access_token, store)

    def test_decode_allows_a_token_without_a_session_id(self, store):
        """A legacy token minted before sessions existed still decodes."""
        from api.config import get_settings

        settings = get_settings()
        payload = {
            "sub": str(uuid4()),
            "exp": datetime.now(UTC) + timedelta(hours=1),
            "iat": datetime.now(UTC),
            "jti": "legacy-jti",
            "type": "access",
        }
        token = jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)
        assert decode_access_token(token, store) is not None


class TestDecodeRefreshToken:
    """Tests for decode_refresh_token function."""

    def test_decodes_valid_refresh_token(self, store):
        """Valid refresh token returns TokenPayload with correct data."""
        # GIVEN
        user_id = uuid4()
        token, expected_jti = create_refresh_token(user_id)

        # WHEN
        payload = decode_refresh_token(token, store)

        # THEN
        assert payload.user_id == user_id
        assert payload.jti == expected_jti

    def test_rejects_access_token(self, store):
        """Access token is rejected when decoded as refresh token."""
        # GIVEN
        user_id = uuid4()
        access_token = create_access_token(user_id)

        # WHEN/THEN
        with pytest.raises(TokenError, match="Invalid token type"):
            decode_refresh_token(access_token, store)

    def test_rejects_expired_refresh_token(self, store):
        """Expired refresh token raises TokenError."""
        # GIVEN
        user_id = uuid4()

        # Create token that expired in the past
        with mock_datetime_offset("api.auth.jwt.datetime", timedelta(days=30)):
            token, _ = create_refresh_token(user_id)

        # WHEN/THEN
        with pytest.raises(TokenError, match="Invalid or expired token"):
            decode_refresh_token(token, store)


class TestRevokeToken:
    """Tests for revoke_token function."""

    def test_adds_jti_to_store(self, store):
        """Revoked token JTI is recorded in the store."""
        # GIVEN
        jti = "test-jti-revoke-123"

        # WHEN
        revoke_token(jti, store)

        # THEN
        assert store.is_jti_revoked(jti) is True

    def test_revoked_token_cannot_be_decoded(self, store):
        """Token with revoked JTI cannot be decoded."""
        # GIVEN
        user_id = uuid4()
        token, jti = create_refresh_token(user_id)

        # WHEN
        revoke_token(jti, store)

        # THEN
        with pytest.raises(TokenError, match="Token has been revoked"):
            decode_refresh_token(token, store)

    def test_revoked_access_token_cannot_be_decoded(self, store):
        """Access token sharing revoked JTI cannot be decoded."""
        # GIVEN
        user_id = uuid4()
        pair = create_token_pair(user_id)

        # Extract JTI from access token
        from api.config import get_settings

        settings = get_settings()
        payload = jwt.decode(
            pair.access_token,
            settings.secret_key,
            algorithms=[ALGORITHM],
            options={"verify_exp": False},
        )
        jti = payload["jti"]

        # WHEN
        revoke_token(jti, store)

        # THEN
        with pytest.raises(TokenError, match="Token has been revoked"):
            decode_access_token(pair.access_token, store)


def test_decode_fails_closed_when_store_unavailable():
    """A store error during the revocation check surfaces as a 401-mapped TokenError."""

    class Down:
        def is_jti_revoked(self, _jti):
            raise RevocationStoreError("down")

    token = create_access_token(uuid4())
    with pytest.raises(TokenError, match="unavailable"):
        decode_access_token(token, Down())


def test_decode_fails_closed_when_session_store_unavailable():
    """A store error during the session revocation check surfaces as a TokenError."""

    # GIVEN a store whose token check passes but whose session check is down
    class SessionDown:
        def is_jti_revoked(self, _jti):
            return False

        def is_session_revoked(self, _sid):
            raise RevocationStoreError("down")

    token = create_access_token(uuid4(), sid="session-1")

    # WHEN / THEN the token is rejected instead of being accepted
    with pytest.raises(TokenError, match="unavailable"):
        decode_access_token(token, SessionDown())


def test_decode_rejects_token_older_than_valid_after(store):
    """A token issued before the user's valid_after cutoff is rejected (M1)."""
    user_id = uuid4()
    token = create_access_token(user_id)
    # Password changed "after" this token was issued.
    store.set_user_valid_after(user_id, datetime.now(UTC) + timedelta(seconds=5))
    with pytest.raises(TokenError, match="revoked"):
        decode_access_token(token, store)


def test_decode_accepts_token_newer_than_valid_after(store):
    """A token issued after the valid_after cutoff still works (M1)."""
    user_id = uuid4()
    store.set_user_valid_after(user_id, datetime.now(UTC) - timedelta(seconds=5))
    token = create_access_token(user_id)
    assert decode_access_token(token, store) == user_id


class TestCutoffWithinOneSecond:
    """The order of a token and the user's cutoff holds inside a single second."""

    SECOND = datetime(2026, 5, 4, 12, 30, 15, tzinfo=UTC)

    @pytest.fixture(autouse=True)
    def _long_lived(self, monkeypatch):
        """Keep tokens of the fixed moment valid."""
        monkeypatch.setattr(get_settings(), "access_token_expire_minutes", 10**8)
        monkeypatch.setattr(get_settings(), "refresh_token_expire_days", 10**5)

    @pytest.mark.parametrize("kind", ["access", "refresh"])
    @pytest.mark.parametrize(
        ("token_at", "cutoff_at", "accepted"),
        [
            (700_000, 200_000, True),
            (200_000, 700_000, False),
            (500_001, 500_000, True),
            (500_000, 500_000, True),
            (499_999, 500_000, False),
        ],
    )
    def test_both_orders(self, store, kind, token_at, cutoff_at, accepted):
        """A token from after the cutoff is accepted, one from before it refused."""
        # GIVEN
        user_id = uuid4()
        pair = create_token_pair(user_id, issued_at=self.SECOND.replace(microsecond=token_at))
        store.set_user_valid_after(user_id, self.SECOND.replace(microsecond=cutoff_at))

        # WHEN / THEN
        self._check(store, kind, pair, accepted)

    @pytest.mark.parametrize("kind", ["access", "refresh"])
    @pytest.mark.parametrize(
        ("cutoff_offset", "accepted"),
        [(timedelta(0), True), (timedelta(seconds=-1), True), (timedelta(microseconds=1), False)],
    )
    def test_token_with_a_whole_second(self, store, kind, cutoff_offset, accepted):
        """A token whose issue time has no fraction counts from the start of its second."""
        # GIVEN
        user_id = uuid4()
        claims = {
            "sub": str(user_id),
            "iat": int(self.SECOND.timestamp()),
            "exp": datetime.now(UTC) + timedelta(hours=1),
            "jti": "a-jti",
            "type": kind,
        }
        token = jwt.encode(claims, get_settings().secret_key, algorithm=ALGORITHM)
        store.set_user_valid_after(user_id, self.SECOND + cutoff_offset)

        # WHEN / THEN
        self._check(store, kind, TokenPair(token, token, 0, "a-jti", ""), accepted)

    @staticmethod
    def _check(store, kind, pair, accepted):
        """Decode one token of the pair and compare the outcome."""
        token = pair.access_token if kind == "access" else pair.refresh_token
        if accepted:
            decode_token(token, kind, store)
        else:
            with pytest.raises(TokenError, match="revoked"):
                decode_token(token, kind, store)


class TestSessionIdFromAccessToken:
    """The store-free session lookup the CSRF middleware runs on every mutation."""

    def test_returns_the_session_id(self):
        """GIVEN an access token WHEN reading its session THEN the sid comes back."""
        token = create_access_token(uuid4(), sid="session-1")

        assert session_id_from_access_token(token) == "session-1"

    def test_reads_an_expired_token(self):
        """GIVEN an expired access token WHEN reading its session THEN the sid comes back.

        Expiry is deliberately not checked here. The CSRF check runs before
        authentication, and skipping it for an expired token would mean a stale session
        cookie waives the check on the way to a 401 that has not happened yet.
        """
        with mock_datetime_offset("api.auth.jwt", timedelta(hours=-24)):
            token = create_access_token(uuid4(), sid="session-1")

        assert session_id_from_access_token(token) == "session-1"

    def test_rejects_a_token_signed_with_another_key(self):
        """GIVEN a token signed elsewhere WHEN reading its session THEN None comes back.

        The signature is the only thing stopping a caller from naming whichever session
        it likes and having the middleware derive that session's token for it.
        """
        forged = jwt.encode(
            {
                "sub": str(uuid4()),
                "exp": datetime.now(UTC) + timedelta(minutes=15),
                "iat": datetime.now(UTC),
                "jti": "j",
                "sid": "someone-elses-session",
                "type": "access",
            },
            "a-different-secret",
            algorithm=ALGORITHM,
        )

        assert session_id_from_access_token(forged) is None

    def test_rejects_a_refresh_token(self):
        """GIVEN a refresh token WHEN reading its session THEN None comes back."""
        token, _ = create_refresh_token(uuid4(), "session-1")

        assert session_id_from_access_token(token) is None

    def test_returns_none_for_a_token_without_a_session(self):
        """GIVEN a token predating sessions WHEN reading its session THEN None."""
        token = jwt.encode(
            {
                "sub": str(uuid4()),
                "exp": datetime.now(UTC) + timedelta(minutes=15),
                "iat": datetime.now(UTC),
                "jti": "j",
                "type": "access",
            },
            get_settings().secret_key,
            algorithm=ALGORITHM,
        )

        assert session_id_from_access_token(token) is None

    def test_returns_none_for_junk(self):
        """GIVEN an unparseable cookie value WHEN reading its session THEN None."""
        assert session_id_from_access_token("not-a-jwt") is None
