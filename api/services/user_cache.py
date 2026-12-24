"""Redis-backed cache for the per-request user lookup."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Protocol, runtime_checkable
from uuid import UUID

import redis

from api.config import get_settings
from api.db.models import User
from api.db.utils import ensure_utc
from api.redis_timeouts import REDIS_TIMEOUTS

logger = logging.getLogger("api.service.user_cache")


@dataclass(frozen=True)
class CachedUserData:
    """Serializable snapshot of a user's non-secret profile fields.

    Deliberately not an ORM object and deliberately without ``hashed_password``:
    it is what lives in Redis, and ``to_user`` rebuilds a transient ``User`` from it.
    """

    id: UUID
    email: str
    first_name: str
    last_name: str
    photo_url: str | None
    created_at: datetime
    email_verified_at: datetime | None
    assistant_objection: bool

    @classmethod
    def from_user(cls, user: User) -> CachedUserData:
        """Build a snapshot from an ORM user.

        :param user: The database user.
        :return: A cacheable snapshot without the password hash.
        """
        return cls(
            id=user.id,
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            photo_url=user.photo_url,
            created_at=user.created_at,
            email_verified_at=user.email_verified_at,
            assistant_objection=user.assistant_objection,
        )

    def to_json(self) -> str:
        """Serialize to a JSON string for Redis.

        :return: JSON text; ``hashed_password`` is never included.
        """
        return json.dumps(
            {
                "id": str(self.id),
                "email": self.email,
                "first_name": self.first_name,
                "last_name": self.last_name,
                "photo_url": self.photo_url,
                "created_at": self.created_at.isoformat(),
                "email_verified_at": (
                    self.email_verified_at.isoformat()
                    if self.email_verified_at is not None
                    else None
                ),
                "assistant_objection": self.assistant_objection,
            }
        )

    @classmethod
    def from_json(cls, raw: str) -> CachedUserData:
        """Parse a JSON string produced by :meth:`to_json`.

        This is the untrusted-input boundary: any malformed or wrong-typed
        value raises ``ValueError`` so the caller can treat it as a cache miss.
        A timestamp without an offset is read as UTC: the previous version writes such
        entries under the same key, which both versions of a deploy share so that an
        invalidation by either one holds for both.

        :param raw: JSON text from Redis.
        :return: The reconstructed snapshot.
        :raises ValueError: If the text is not a valid object for this shape.
        """
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("cached user data must be a JSON object")
        try:
            email_verified_at = data["email_verified_at"]
            return cls(
                id=UUID(data["id"]),
                email=data["email"],
                first_name=data["first_name"],
                last_name=data["last_name"],
                photo_url=data["photo_url"],
                created_at=ensure_utc(datetime.fromisoformat(data["created_at"])),
                email_verified_at=(
                    ensure_utc(datetime.fromisoformat(email_verified_at))
                    if email_verified_at is not None
                    else None
                ),
                assistant_objection=data["assistant_objection"],
            )
        except (KeyError, TypeError, AttributeError) as e:
            raise ValueError("invalid cached user data") from e

    def to_user(self) -> User:
        """Rebuild a transient ``User`` (not bound to any session).

        ``hashed_password`` is set to an empty string: read paths never read it,
        and write paths take a fresh session-bound user instead.

        :return: A transient ``User`` carrying the cached profile fields.
        """
        return User(
            id=self.id,
            email=self.email,
            hashed_password="",
            first_name=self.first_name,
            last_name=self.last_name,
            photo_url=self.photo_url,
            created_at=self.created_at,
            email_verified_at=self.email_verified_at,
            assistant_objection=self.assistant_objection,
        )


@runtime_checkable
class UserCacheStore(Protocol):
    """Cache backend for the per-request user profile lookup."""

    def get(self, user_id: UUID) -> CachedUserData | None:
        """Return the cached snapshot if present and unexpired, else ``None``.

        :param user_id: The user ID to look up.
        :return: The cached snapshot or ``None`` if absent or expired.
        """
        ...

    def set(self, data: CachedUserData, ttl_seconds: int) -> None:
        """Store ``data`` under its own id for ``ttl_seconds``.

        :param data: The snapshot to cache.
        :param ttl_seconds: Time to live in seconds.
        """
        ...

    def invalidate(self, user_id: UUID) -> None:
        """Drop the cached snapshot for ``user_id`` if any.

        :param user_id: The user ID to invalidate.
        """
        ...


class InMemoryUserCache:
    """Process-local UserCacheStore for dev and tests (not shared across replicas)."""

    def __init__(self) -> None:
        self._entries: dict[UUID, tuple[CachedUserData, datetime]] = {}
        self._lock = threading.Lock()

    def get(self, user_id: UUID) -> CachedUserData | None:
        """Return the cached snapshot if present and unexpired, else ``None``.

        :param user_id: The user ID to look up.
        :return: The cached snapshot or ``None`` if absent or expired.
        """
        with self._lock:
            entry = self._entries.get(user_id)
            if entry is None:
                return None
            data, expires_at = entry
            if expires_at <= datetime.now(UTC):
                del self._entries[user_id]
                return None
            return data

    def set(self, data: CachedUserData, ttl_seconds: int) -> None:
        """Store ``data`` under its own id for ``ttl_seconds``.

        A non-positive TTL is not stored (the entry would expire immediately),
        keeping behaviour identical to ``RedisUserCache``.

        :param data: The snapshot to cache.
        :param ttl_seconds: Time to live in seconds; values below 1 are not stored.
        """
        if ttl_seconds < 1:
            return
        expires_at = datetime.now(UTC) + timedelta(seconds=ttl_seconds)
        with self._lock:
            self._entries[data.id] = (data, expires_at)

    def invalidate(self, user_id: UUID) -> None:
        """Drop the cached snapshot for ``user_id`` if any.

        :param user_id: The user ID to invalidate.
        """
        with self._lock:
            self._entries.pop(user_id, None)

    def clear(self) -> None:
        """Drop all cached snapshots (test helper).

        :return: None
        """
        with self._lock:
            self._entries.clear()


class RedisUserCache:
    """Redis-backed UserCacheStore shared across replicas.

    Fail-open: a ``redis.RedisError`` is logged and swallowed so a degraded Redis
    never fails a request (the request falls back to the database).
    """

    def __init__(self, client: redis.Redis) -> None:
        self._client = client

    @staticmethod
    def _key(user_id: UUID) -> str:
        return f"user:profile:v2:{user_id}"

    def get(self, user_id: UUID) -> CachedUserData | None:
        """Return the cached snapshot, or ``None`` on miss/error/corruption.

        :param user_id: The user ID to look up.
        :return: The cached snapshot or ``None`` if absent, expired, or on error.
        """
        try:
            raw = self._client.get(self._key(user_id))
        except redis.RedisError:
            logger.warning(
                "user cache read failed",
                exc_info=True,
                extra={
                    "event": "user_cache_error",
                    "op": "get",
                    "user_id": str(user_id),
                },
            )
            return None
        if raw is None:
            return None
        try:
            text = raw.decode() if isinstance(raw, bytes) else str(raw)
            return CachedUserData.from_json(text)
        except ValueError:
            return None

    def set(self, data: CachedUserData, ttl_seconds: int) -> None:
        """Store the snapshot under its user id with a TTL; no-op on error.

        A non-positive TTL is not stored (Redis ``EX`` requires a positive value),
        keeping behaviour identical to ``InMemoryUserCache``.

        :param data: The snapshot to cache.
        :param ttl_seconds: Time to live in seconds; values below 1 are not stored.
        """
        if ttl_seconds < 1:
            return
        try:
            self._client.set(self._key(data.id), data.to_json(), ex=ttl_seconds)
        except redis.RedisError:
            logger.warning(
                "user cache write failed",
                exc_info=True,
                extra={
                    "event": "user_cache_error",
                    "op": "set",
                    "user_id": str(data.id),
                },
            )

    def invalidate(self, user_id: UUID) -> None:
        """Delete the cached snapshot; no-op on error (TTL is the backstop).

        :param user_id: The user ID to invalidate.
        """
        try:
            self._client.delete(self._key(user_id))
        except redis.RedisError:
            logger.warning(
                "user cache invalidate failed",
                exc_info=True,
                extra={
                    "event": "user_cache_error",
                    "op": "invalidate",
                    "user_id": str(user_id),
                },
            )


@lru_cache
def get_user_cache() -> UserCacheStore:
    """Return the process-wide user cache, Redis-backed when configured.

    A ``RedisUserCache`` when ``redis_url`` is set (production), otherwise an
    in-memory store for dev and tests. Mirrors ``get_revocation_store``.

    :return: The process-wide user cache store.
    """
    settings = get_settings()
    if settings.redis_url:
        client = redis.from_url(settings.redis_url, **REDIS_TIMEOUTS)
        return RedisUserCache(client)
    return InMemoryUserCache()
