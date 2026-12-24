"""Tests for the user profile cache."""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from api.db.models import User
from api.services.user_cache import CachedUserData


def _sample_user(
    email_verified_at: datetime | None = None, assistant_objection: bool = False
) -> User:
    return User(
        id=uuid4(),
        email="alice@example.com",
        hashed_password="secret-hash",
        first_name="Alice",
        last_name="Smith",
        photo_url="key/photo.jpg",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        email_verified_at=email_verified_at,
        assistant_objection=assistant_objection,
    )


def test_cached_user_data_roundtrips_through_json():
    user = _sample_user()
    data = CachedUserData.from_user(user)
    restored = CachedUserData.model_validate_json(data.model_dump_json())
    assert restored == data
    assert restored.email == "alice@example.com"


def test_cached_user_data_never_serializes_hashed_password():
    data = CachedUserData.from_user(_sample_user())
    assert "secret-hash" not in data.model_dump_json()


def test_cached_user_data_roundtrip_preserves_email_verified_at_when_set():
    """A verified user's timestamp survives a JSON roundtrip."""
    verified_at = datetime(2026, 1, 5, tzinfo=UTC)
    user = _sample_user(email_verified_at=verified_at)
    data = CachedUserData.from_user(user)
    restored = CachedUserData.model_validate_json(data.model_dump_json())
    assert restored == data
    assert restored.email_verified_at == verified_at


def test_cached_user_data_roundtrip_preserves_email_verified_at_when_none():
    """An unverified user's None survives a JSON roundtrip."""
    user = _sample_user(email_verified_at=None)
    data = CachedUserData.from_user(user)
    restored = CachedUserData.model_validate_json(data.model_dump_json())
    assert restored == data
    assert restored.email_verified_at is None


def test_assistant_objection_survives_the_cache_roundtrip_and_to_user():
    """The objection flag is part of the snapshot, so a cached request still sees it."""
    # GIVEN
    user = _sample_user(assistant_objection=True)

    # WHEN
    data = CachedUserData.model_validate_json(CachedUserData.from_user(user).model_dump_json())

    # THEN
    assert data.assistant_objection is True
    assert data.to_user().assistant_objection is True


def _entry(created_at: str, email_verified_at: str) -> str:
    """A cache entry as text, with the two timestamps written exactly as given."""
    return (
        '{"id": "6f1c2b9a-8e4d-4f30-a2ab-45cd6f1c2b9a", "email": "a@example.com", '
        '"first_name": "A", "last_name": "B", "photo_url": null, '
        f'"created_at": "{created_at}", "email_verified_at": "{email_verified_at}", '
        '"assistant_objection": false}'
    )


def test_an_entry_without_an_offset_is_read_as_utc():
    # GIVEN
    raw = _entry("2026-01-02T03:04:05.123456", "2026-01-05T06:07:08.654321")

    # WHEN
    data = CachedUserData.model_validate_json(raw)

    # THEN
    assert data.created_at.tzinfo == UTC
    assert data.created_at == datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=UTC)
    assert data.email_verified_at is not None
    assert data.email_verified_at.tzinfo == UTC
    assert data.email_verified_at == datetime(2026, 1, 5, 6, 7, 8, 654321, tzinfo=UTC)


def test_an_entry_with_an_offset_keeps_its_instant():
    # GIVEN
    raw = _entry("2026-01-02T08:04:05.123456+05:00", "2026-01-05T06:07:08.654321+00:00")

    # WHEN
    data = CachedUserData.model_validate_json(raw)

    # THEN
    assert data.created_at == datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=UTC)
    assert data.email_verified_at == datetime(2026, 1, 5, 6, 7, 8, 654321, tzinfo=UTC)


def test_a_new_users_snapshot_is_written_with_an_offset_the_previous_version_reads():
    """The previous version parses the field with a plain ``datetime.fromisoformat``."""
    # GIVEN
    user = User(email="new@example.com", hashed_password="hash", first_name="N", last_name="U")

    # WHEN
    written = json.loads(CachedUserData.from_user(user).model_dump_json())["created_at"]

    # THEN
    read = datetime.fromisoformat(written)
    assert read.utcoffset() == timedelta(0)
    assert read == user.created_at


def test_an_entry_without_the_email_verified_at_key_raises_value_error():
    """A payload shaped like the old v1 cache entry lacks the key and must miss, not crash."""
    payload = json.dumps(
        {
            "id": str(uuid4()),
            "email": "old@example.com",
            "first_name": "Old",
            "last_name": "Shape",
            "photo_url": None,
            "created_at": datetime(2026, 1, 1, tzinfo=UTC).isoformat(),
        }
    )
    with pytest.raises(ValueError, match="email_verified_at"):
        CachedUserData.model_validate_json(payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "marker"),
        ("email", ["marker"]),
        ("first_name", None),
        ("photo_url", ["marker"]),
        ("created_at", "marker"),
        ("assistant_objection", "marker"),
        ("assistant_objection", 1),
    ],
)
def test_an_entry_with_a_wrong_typed_field_raises_an_error_without_its_value(field, value):
    """
    GIVEN a cache entry with one field of a wrong type
    WHEN it is read
    THEN the ValueError names the field and does not quote the value
    """
    # GIVEN
    entry = json.loads(CachedUserData.from_user(_sample_user()).model_dump_json())
    raw = json.dumps(entry | {field: value})

    # WHEN
    with pytest.raises(ValueError, match=field) as raised:
        CachedUserData.model_validate_json(raw)

    # THEN
    assert "marker" not in str(raised.value)


def test_a_snapshot_cannot_be_changed():
    """Every request that hits the in-memory cache shares one snapshot."""
    data = CachedUserData.from_user(_sample_user())
    with pytest.raises(ValidationError, match="frozen"):
        data.email = "other@example.com"


def test_to_user_rebuilds_user_with_empty_hash():
    user = _sample_user()
    restored = CachedUserData.from_user(user).to_user()
    assert isinstance(restored, User)
    assert restored.id == user.id
    assert restored.email == user.email
    assert restored.first_name == user.first_name
    assert restored.hashed_password == ""


def test_to_user_carries_email_verified_at():
    """to_user() threads email_verified_at through to the rebuilt transient User."""
    verified_at = datetime(2026, 1, 5, tzinfo=UTC)
    user = _sample_user(email_verified_at=verified_at)
    restored = CachedUserData.from_user(user).to_user()
    assert restored.email_verified_at == verified_at


def test_in_memory_cache_get_set_invalidate():
    """Set, get, and invalidate a cache entry."""
    from api.services.user_cache import InMemoryUserCache

    cache = InMemoryUserCache()
    data = CachedUserData.from_user(_sample_user())
    assert cache.get(data.id) is None
    cache.set(data, ttl_seconds=60)
    assert cache.get(data.id) == data
    cache.invalidate(data.id)
    assert cache.get(data.id) is None


def test_in_memory_cache_expires_entries():
    """Expired entries return None on get."""
    from api.services.user_cache import InMemoryUserCache

    cache = InMemoryUserCache()
    data = CachedUserData.from_user(_sample_user())
    cache.set(data, ttl_seconds=-1)  # already expired
    assert cache.get(data.id) is None


def test_caches_skip_nonpositive_ttl():
    """A TTL below 1 is not stored by either backend, giving a consistent miss."""
    import fakeredis

    from api.services.user_cache import InMemoryUserCache, RedisUserCache

    data = CachedUserData.from_user(_sample_user())

    in_memory = InMemoryUserCache()
    in_memory.set(data, ttl_seconds=0)
    assert in_memory.get(data.id) is None

    redis_cache = RedisUserCache(fakeredis.FakeStrictRedis())
    redis_cache.set(data, ttl_seconds=0)
    assert redis_cache.get(data.id) is None


def test_in_memory_cache_satisfies_protocol():
    """InMemoryUserCache implements the UserCacheStore protocol."""
    from api.services.user_cache import InMemoryUserCache, UserCacheStore

    assert isinstance(InMemoryUserCache(), UserCacheStore)


def test_redis_cache_roundtrip_and_key():
    """Redis cache roundtrips data and stores with correct TTL."""

    import fakeredis

    from api.services.user_cache import RedisUserCache

    client = fakeredis.FakeStrictRedis()
    cache = RedisUserCache(client)
    data = CachedUserData.from_user(_sample_user())
    cache.set(data, ttl_seconds=60)
    assert cache.get(data.id) == data
    assert client.ttl(f"user:profile:v2:{data.id}") > 0


def test_redis_cache_invalidate_removes_key():
    """Invalidation removes the key from cache."""

    import fakeredis

    from api.services.user_cache import RedisUserCache

    client = fakeredis.FakeStrictRedis()
    cache = RedisUserCache(client)
    data = CachedUserData.from_user(_sample_user())
    cache.set(data, ttl_seconds=60)
    cache.invalidate(data.id)
    assert cache.get(data.id) is None


def test_redis_cache_is_fail_open_on_errors():
    """Redis errors are logged and swallowed, returning None or no-op."""
    from unittest.mock import MagicMock

    import fakeredis
    import redis

    from api.services.user_cache import RedisUserCache

    client = MagicMock(spec=fakeredis.FakeStrictRedis)
    client.get.side_effect = redis.RedisError("down")
    client.set.side_effect = redis.RedisError("down")
    client.delete.side_effect = redis.RedisError("down")
    cache = RedisUserCache(client)
    data = CachedUserData.from_user(_sample_user())
    # None of these raise:
    assert cache.get(data.id) is None
    cache.set(data, ttl_seconds=60)
    cache.invalidate(data.id)


def test_redis_cache_treats_corrupted_value_as_miss():
    """Corrupted cached values (non-JSON, null, number, invalid UTF-8) return None."""
    import fakeredis

    from api.services.user_cache import RedisUserCache

    client = fakeredis.FakeStrictRedis()
    cache = RedisUserCache(client)
    key_template = RedisUserCache._key

    # Test non-JSON bytes
    user_id = uuid4()
    client.set(key_template(user_id), b"not json")
    assert cache.get(user_id) is None

    # Test JSON null
    user_id = uuid4()
    client.set(key_template(user_id), b"null")
    assert cache.get(user_id) is None

    # Test JSON number
    user_id = uuid4()
    client.set(key_template(user_id), b"42")
    assert cache.get(user_id) is None

    # Test invalid UTF-8
    user_id = uuid4()
    client.set(key_template(user_id), b"\xff\xfe")
    assert cache.get(user_id) is None

    # Test wrong-typed id (integer instead of string)
    user_id = uuid4()
    client.set(
        key_template(user_id),
        b'{"id": 42, "email": "e@x.com", "first_name": "A", "last_name": "B", "photo_url": null, '
        b'"created_at": "2026-01-01T00:00:00+00:00", "email_verified_at": null}',
    )
    assert cache.get(user_id) is None

    # Test unparseable uuid
    user_id = uuid4()
    client.set(
        key_template(user_id),
        b'{"id": "not-a-uuid", "email": "e@x.com", "first_name": "A", "last_name": "B", '
        b'"photo_url": null, "created_at": "2026-01-01T00:00:00+00:00", "email_verified_at": null}',
    )
    assert cache.get(user_id) is None


def test_redis_cache_satisfies_protocol():
    """RedisUserCache implements the UserCacheStore protocol."""
    import fakeredis

    from api.services.user_cache import RedisUserCache, UserCacheStore

    assert isinstance(RedisUserCache(fakeredis.FakeStrictRedis()), UserCacheStore)


def test_ttl_setting_defaults_to_60():
    """TTL setting defaults to 60 seconds."""
    from api.config import get_settings

    assert get_settings().user_cache_ttl_seconds == 60


def test_get_user_cache_is_singleton():
    """get_user_cache returns the same instance (singleton pattern)."""
    from api.services.user_cache import UserCacheStore, get_user_cache

    get_user_cache.cache_clear()
    first = get_user_cache()
    second = get_user_cache()
    assert first is second
    assert isinstance(first, UserCacheStore)
