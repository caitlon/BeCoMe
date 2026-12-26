"""Check that no request of an application asks a store on the event loop.

A deployed service keeps the stores in Redis, and its client here is synchronous: on the event
loop, the wait for an answer stops every other request. The suite runs on the in-memory stores,
so the public methods of every store class are watched, of both variants, and the count of
``FallbackLimiter``.

A call counts when it is made on an event loop while a request of an application is served.
A test that calls a store from async code of its own serves none.
"""

import asyncio
import functools
import inspect
from collections.abc import Callable
from contextvars import ContextVar
from typing import Any

from starlette.applications import Starlette
from starlette.types import Receive, Scope, Send

from api.assistant.rate_limit import InMemoryAssistantThrottle, RedisAssistantThrottle
from api.auth.email_throttle import InMemoryEmailSendThrottle, RedisEmailSendThrottle
from api.auth.login_throttle import InMemoryLoginThrottle, RedisLoginThrottle
from api.auth.revocation_store import InMemoryRevocationStore, RedisRevocationStore
from api.middleware.rate_limit import FallbackLimiter
from api.services.email_policy import InMemoryDomainVerdictCache, RedisDomainVerdictCache
from api.services.user_cache import InMemoryUserCache, RedisUserCache

WATCHED_CLASSES: tuple[type, ...] = (
    InMemoryRevocationStore,
    RedisRevocationStore,
    InMemoryUserCache,
    RedisUserCache,
    InMemoryLoginThrottle,
    RedisLoginThrottle,
    InMemoryEmailSendThrottle,
    RedisEmailSendThrottle,
    InMemoryDomainVerdictCache,
    RedisDomainVerdictCache,
    InMemoryAssistantThrottle,
    RedisAssistantThrottle,
)
WATCHED_MARK = "_become_store_guard"
_serving: ContextVar[bool] = ContextVar("store_guard_serving", default=False)

# One name for each call made on the event loop that no test has reported yet.
violations: list[str] = []


def public_methods(cls: type) -> list[str]:
    """Name the methods of a class that other code calls."""
    return [n for n, f in vars(cls).items() if not n.startswith("_") and inspect.isfunction(f)]


def _watch(cls: type, name: str) -> None:
    method: Callable[..., Any] = getattr(cls, name)

    @functools.wraps(method)
    def watched(*args: Any, **kwargs: Any) -> Any:
        if _serving.get() and asyncio._get_running_loop() is not None:
            violations.append(f"{cls.__name__}.{name}")
        return method(*args, **kwargs)

    setattr(watched, WATCHED_MARK, True)
    setattr(cls, name, watched)


def install() -> None:
    """Watch the stores, for the rest of the process.

    A violation is kept, not raised, so that code under test cannot swallow it.
    """
    app_call = Starlette.__call__
    if hasattr(app_call, WATCHED_MARK):
        return

    async def serving_call(app: Starlette, scope: Scope, receive: Receive, send: Send) -> None:
        token = _serving.set(scope["type"] == "http")
        try:
            await app_call(app, scope, receive, send)
        finally:
            _serving.reset(token)

    setattr(serving_call, WATCHED_MARK, True)
    Starlette.__call__ = serving_call  # type: ignore[method-assign]
    for cls in WATCHED_CLASSES:
        for name in public_methods(cls):
            _watch(cls, name)
    _watch(FallbackLimiter, "_check_request_limit")


def take_violations() -> list[str]:
    """Return the violations recorded since the last call, each once, and forget them."""
    found = list(dict.fromkeys(violations))
    violations.clear()
    return found
