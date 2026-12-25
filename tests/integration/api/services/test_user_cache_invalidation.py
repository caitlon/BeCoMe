"""Mutations invalidate the cached user snapshot."""

from api.services.account_deletion_service import AccountDeletionService
from api.services.user_cache import CachedUserData, InMemoryUserCache
from api.services.user_service import UserService


def test_update_user_invalidates_cache(session):
    cache = InMemoryUserCache()
    service = UserService(session, user_cache=cache)
    user = service.create_user(
        email="u@example.com", password="pw-123456", first_name="U", last_name="Ser"
    )
    cache.set(CachedUserData.from_user(user), ttl_seconds=60)

    service.update_user(user, first_name="Changed")

    assert cache.get(user.id) is None


def test_change_password_invalidates_cache(session):
    """change_password drops the cached snapshot after the hash is updated."""
    cache = InMemoryUserCache()
    service = UserService(session, user_cache=cache)
    user = service.create_user(
        email="u@example.com", password="pw-123456", first_name="U", last_name="Ser"
    )
    cache.set(CachedUserData.from_user(user), ttl_seconds=60)

    service.change_password(user, current_password="pw-123456", new_password="pw-654321")

    assert cache.get(user.id) is None


def test_replace_photo_key_invalidates_cache(session):
    """replace_photo_key drops the cached snapshot after the photo key is updated."""
    cache = InMemoryUserCache()
    service = UserService(session, user_cache=cache)
    user = service.create_user(
        email="u@example.com", password="pw-123456", first_name="U", last_name="Ser"
    )
    cache.set(CachedUserData.from_user(user), ttl_seconds=60)

    service.replace_photo_key(user.id, "some/key.jpg")

    assert cache.get(user.id) is None


def test_account_deletion_invalidates_cache(session):
    """The deletion of an account drops the cached snapshot after the row is removed."""
    cache = InMemoryUserCache()
    service = UserService(session, user_cache=cache)
    user = service.create_user(
        email="u@example.com", password="pw-123456", first_name="U", last_name="Ser"
    )
    cache.set(CachedUserData.from_user(user), ttl_seconds=60)

    AccountDeletionService(session, cache).delete(user.id, [])

    assert cache.get(user.id) is None
