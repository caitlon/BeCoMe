"""Links mailed by an earlier version of the application keep working.

The database holds a digest of each token, written before the deploy that reads it, so the
digest here is a literal and not a call to the code under test.
"""

from datetime import timedelta

import pytest

from api.auth.password import hash_password
from api.db.models import EmailVerificationToken, PasswordResetToken, User
from api.db.utils import utc_now
from api.services.email_verification_service import EmailVerificationService
from api.services.password_reset_service import PasswordResetService

RAW_TOKEN = "link-mailed-before-the-deploy"
STORED_DIGEST = (
    "13afd80bf9a18c9d40e8d63dcaa48ee3dab28d776aa76449495540e51eeffbbc"  # pragma: allowlist secret
)


@pytest.fixture
def user(session):
    """An account whose address is not confirmed yet."""
    account = User(
        email="user@example.com",
        hashed_password=hash_password("OldPassword1!"),
        first_name="Test",
        last_name="User",
    )
    session.add(account)
    session.commit()
    return account


def test_a_stored_reset_token_is_redeemed(session, user):
    # GIVEN
    session.add(
        PasswordResetToken(
            user_id=user.id, token_hash=STORED_DIGEST, expires_at=utc_now() + timedelta(hours=1)
        )
    )
    session.commit()

    # WHEN
    found = PasswordResetService(session).resolve_valid_token(RAW_TOKEN)

    # THEN
    assert found.id == user.id


def test_a_stored_activation_token_is_redeemed(session, user):
    # GIVEN
    session.add(
        EmailVerificationToken(
            user_id=user.id,
            token_hash=STORED_DIGEST,
            hashed_password=hash_password("OldPassword1!"),
            first_name="Test",
            last_name="User",
            expires_at=utc_now() + timedelta(hours=1),
        )
    )
    session.commit()
    service = EmailVerificationService(session)

    # WHEN
    activated = service.activate(service.resolve_pending_activation(RAW_TOKEN), "OldPassword1!")

    # THEN
    assert activated.id == user.id
    assert activated.email_verified_at is not None
