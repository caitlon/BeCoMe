"""Tests for User, PasswordResetToken, and EmailVerificationToken models."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import IntegrityError, StatementError

from api.db.models import EmailVerificationToken, PasswordResetToken, User


class TestUserModel:
    """Tests for User model."""

    def test_valid_email_passes_validation(self):
        """
        GIVEN valid email format
        WHEN User is validated
        THEN User is created successfully
        """
        # WHEN
        user = User.model_validate(
            {
                "email": "valid@example.com",
                "hashed_password": "hash",
                "first_name": "Test",
                "last_name": "User",
            }
        )

        # THEN
        assert user.email == "valid@example.com"

    def test_create_user(self, session):
        # GIVEN
        user = User(
            email="test@example.com",
            hashed_password="hashed123",
            first_name="John",
            last_name="Doe",
        )

        # WHEN
        session.add(user)
        session.commit()
        session.refresh(user)

        # THEN
        assert user.id is not None
        assert user.email == "test@example.com"
        assert user.created_at is not None
        assert user.email_verified_at is None

    def test_user_email_unique(self, session):
        # GIVEN
        user1 = User(
            email="unique@example.com",
            hashed_password="hash1",
            first_name="First",
            last_name="User",
        )
        user2 = User(
            email="unique@example.com",
            hashed_password="hash2",
            first_name="Second",
            last_name="User",
        )
        session.add(user1)
        session.commit()

        # WHEN/THEN
        session.add(user2)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


class TestPasswordResetTokenModel:
    """Tests for PasswordResetToken model."""

    def test_create_reset_token(self, session):
        # GIVEN
        user = User(
            email="user@example.com",
            hashed_password="hash",
            first_name="Test",
            last_name="User",
        )
        session.add(user)
        session.commit()

        # WHEN
        token = PasswordResetToken(
            user_id=user.id,
            token_hash="a" * 64,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        session.add(token)
        session.commit()
        session.refresh(token)

        # THEN
        assert token.token_hash == "a" * 64
        assert token.used_at is None
        assert token.user_id == user.id

    def test_reset_token_unique(self, session):
        # GIVEN
        user = User(
            email="user@example.com",
            hashed_password="hash",
            first_name="Test",
            last_name="User",
        )
        session.add(user)
        session.commit()

        shared_hash = "b" * 64

        token1 = PasswordResetToken(
            user_id=user.id,
            token_hash=shared_hash,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        session.add(token1)
        session.commit()

        # WHEN/THEN: duplicate token hash should fail
        token2 = PasswordResetToken(
            user_id=user.id,
            token_hash=shared_hash,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        session.add(token2)
        with pytest.raises(IntegrityError):
            session.commit()

    def test_user_can_have_multiple_reset_tokens(self, session):
        # GIVEN
        user = User(
            email="user@example.com",
            hashed_password="hash",
            first_name="Test",
            last_name="User",
        )
        session.add(user)
        session.commit()

        # WHEN: multiple tokens for same user (e.g., requested reset twice)
        token1 = PasswordResetToken(
            user_id=user.id,
            token_hash="c" * 64,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        token2 = PasswordResetToken(
            user_id=user.id,
            token_hash="d" * 64,
            expires_at=datetime.now(UTC) + timedelta(hours=2),
        )
        session.add_all([token1, token2])
        session.commit()

        # THEN
        session.refresh(user)
        assert len(user.reset_tokens) == 2


class TestEmailVerificationTokenModel:
    """Tests for EmailVerificationToken model."""

    def test_create_verification_token(self, session):
        # GIVEN
        user = User(
            email="user@example.com",
            hashed_password="hash",
            first_name="Test",
            last_name="User",
        )
        session.add(user)
        session.commit()

        # WHEN
        token = EmailVerificationToken(
            user_id=user.id,
            token_hash="a" * 64,
            hashed_password="hash",
            first_name="Test",
            last_name="User",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        session.add(token)
        session.commit()
        session.refresh(token)

        # THEN
        assert token.token_hash == "a" * 64
        assert token.used_at is None
        assert token.user_id == user.id

    def test_verification_token_unique(self, session):
        # GIVEN
        user = User(
            email="user@example.com",
            hashed_password="hash",
            first_name="Test",
            last_name="User",
        )
        session.add(user)
        session.commit()

        shared_hash = "b" * 64

        token1 = EmailVerificationToken(
            user_id=user.id,
            token_hash=shared_hash,
            hashed_password="hash",
            first_name="Test",
            last_name="User",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        session.add(token1)
        session.commit()

        # WHEN/THEN: duplicate token hash should fail
        token2 = EmailVerificationToken(
            user_id=user.id,
            token_hash=shared_hash,
            hashed_password="hash",
            first_name="Test",
            last_name="User",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        session.add(token2)
        with pytest.raises(IntegrityError):
            session.commit()

    def test_user_can_have_multiple_verification_tokens(self, session):
        # GIVEN
        user = User(
            email="user@example.com",
            hashed_password="hash",
            first_name="Test",
            last_name="User",
        )
        session.add(user)
        session.commit()

        # WHEN: multiple tokens for same user (e.g., re-sent verification email)
        token1 = EmailVerificationToken(
            user_id=user.id,
            token_hash="c" * 64,
            hashed_password="hash",
            first_name="Test",
            last_name="User",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        token2 = EmailVerificationToken(
            user_id=user.id,
            token_hash="d" * 64,
            hashed_password="hash",
            first_name="Test",
            last_name="User",
            expires_at=datetime.now(UTC) + timedelta(hours=2),
        )
        session.add_all([token1, token2])
        session.commit()

        # THEN
        session.refresh(user)
        assert len(user.verification_tokens) == 2


class TestTimestampColumns:
    """How a timestamp column takes and returns a value on SQLite."""

    def test_an_aware_value_reads_back_as_utc_at_the_same_instant(self, session):
        # GIVEN
        moment = datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=timezone(timedelta(hours=5)))
        user = User(
            email="zone@example.com",
            hashed_password="hash",
            first_name="Zone",
            last_name="User",
            created_at=moment,
        )

        # WHEN
        session.add(user)
        session.commit()
        session.refresh(user)

        # THEN
        assert user.created_at == moment
        assert user.created_at.tzinfo == UTC

    def test_a_naive_value_is_refused(self, session):
        # GIVEN
        session.add(
            User(
                email="naive@example.com",
                hashed_password="hash",
                first_name="Naive",
                last_name="User",
                created_at=datetime(2026, 1, 2, 3, 4, 5),
            )
        )

        # WHEN / THEN
        with pytest.raises(StatementError, match="timezone information"):
            session.commit()
