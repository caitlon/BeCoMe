"""Rate limiting configuration for API endpoints."""

import functools
import inspect
import logging
import math
import threading
import time
from collections import Counter
from collections.abc import Callable
from typing import Any, cast, override
from uuid import UUID

from fastapi import Request
from limits.strategies import RateLimiter
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.responses import Response

from api.config import Settings, get_settings
from api.observability.foreign_records import reduce_foreign_record
from api.redis_timeouts import REDIS_TIMEOUTS
from api.store_threads import run_in_store_thread
from api.utils.client_ip import get_client_ip

logger = logging.getLogger("api.ratelimit")

# The limiter's default limits, counted by enforce_default_limits for every route.
LIMIT_DEFAULT = "300/minute"
LIMIT_DEFAULT_BURST = "20/second"
# Limits used when the Redis store is unreachable: the limiter degrades to
# per-instance in-memory limiting instead of letting requests through unthrottled.
LIMIT_FALLBACK = "60/minute"

# One record of each kind in this many seconds, from each process.
_RECORD_INTERVAL = 60.0

# What slowapi logs when it refuses a request; rate_limit_handler logs the same refusal.
_SLOWAPI_REFUSAL = "ratelimit %s (%s) exceeded at endpoint: %s"
# What it logs when it leaves its store for the memory of the process.
_SLOWAPI_STORE_DOWN = "Rate limit storage unreachable - falling back to in-memory storage"


class LimiterLog(logging.Filter):
    """Write what happens to the rate limiter itself as records of ``api.ratelimit``.

    slowapi gives its logger a handler that writes nothing. This filter sits on that logger, so it
    sees a record before any handler and before the error tracker, and holds back what it has dealt
    with: a failure is one record and one event. The start and the end of an outage of the store
    get an event name each. Any other record at WARNING or above becomes ``rate_limiter_record``
    with slowapi's own template and place, without the values, so none holds the key of a limit.

    An outage can fail every request, so each kind is written once in ``_RECORD_INTERVAL`` seconds,
    and ``unwritten`` counts the ones held back before it. A change of the store that was held back
    is written later if it still holds.

    slowapi takes a PING for the end of an outage, and a store that is full answers one and refuses
    to write. So its own message about the end is not used: :class:`FallbackLimiter` reports the end
    when it has counted a request in the store.

    :param clock: Returns a time in seconds that never goes back.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__()
        self._clock = clock
        self._lock = threading.Lock()
        self._last_written: dict[str, float] = {}
        # What happened since the last record, by kind.
        self._happened: Counter[str] = Counter()
        self._store_down = False
        self._written_store_down = False
        # How often the store has failed since the process started.
        self.failures = 0

    def _take(self, kind: str) -> int | None:
        """Ask to write a record of one kind. The caller holds the lock.

        :param kind: What tells this kind from the others.
        :return: The number held back since the last record, or ``None`` when it is too early.
        """
        now = self._clock()
        if now - self._last_written.get(kind, -math.inf) < _RECORD_INTERVAL:
            return None
        self._last_written[kind] = now
        return self._happened.pop(kind) - 1

    def _due(self, kind: str) -> int | None:
        """Count one happening and ask to write it, as :meth:`_take` does."""
        with self._lock:
            self._happened[kind] += 1
            return self._take(kind)

    def _turn(self, *, down: bool) -> None:
        """Remember where the limits are counted from now on. The caller holds the lock."""
        if down != self._store_down:
            self._store_down = down
            self._happened[self._store_event(down)] += 1

    def store_failed(self) -> None:
        """Write that the store has failed. Call it while handling the exception."""
        with self._lock:
            self.failures += 1
            self._turn(down=True)
        self.write_store_change(failing=True)

    def store_is_down(self) -> None:
        """Write that the store is down, if the last record says anything else.

        A count that the store takes in the moment between its failure and slowapi's move to memory
        can hide that failure, and slowapi reports it once.
        """
        if not self._store_down:
            with self._lock:
                self._turn(down=True)
        self.write_store_change()

    def store_counted(self, failures_before: int) -> None:
        """Write that the store counts again, if it has just been down.

        :param failures_before: What ``failures`` was before the count. When it has grown since,
            the store failed after it took this count, and the count says nothing about it now.
        """
        if self._store_down:
            with self._lock:
                if self.failures == failures_before:
                    self._turn(down=False)
        self.write_store_change()

    @staticmethod
    def _store_event(down: bool) -> str:
        return "rate_limit_store_down" if down else "rate_limit_store_recovered"

    def write_store_change(self, *, failing: bool = False) -> None:
        """Write the state of the store, unless the last record says it or it is too early.

        :param failing: True inside the ``except`` that handles the failure of the store.
        """
        if self._store_down == self._written_store_down:
            return
        with self._lock:
            down = self._store_down
            if down == self._written_store_down:
                return
            unwritten = self._take(self._store_event(down))
            if unwritten is None:
                return
            self._written_store_down = down
        if down:
            logger.warning(
                "Rate limit store unreachable, counting in this process",
                exc_info=failing,
                extra={"event": "rate_limit_store_down", "unwritten": unwritten},
            )
        else:
            logger.info(
                "Rate limit store is back",
                extra={"event": "rate_limit_store_recovered", "unwritten": unwritten},
            )

    def write_uncounted(self) -> None:
        """Write that a request was counted nowhere. Call it while handling the exception."""
        if (unwritten := self._due("rate_limit_unavailable")) is not None:
            logger.error(
                "Rate limit could not be counted",
                exc_info=True,
                extra={"event": "rate_limit_unavailable", "unwritten": unwritten},
            )

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        """Write a record of slowapi's logger as one of the application's.

        :param record: The record slowapi logged.
        :return: False for a record at WARNING or above, which goes no further.
        """
        if record.levelno < logging.WARNING:
            return True
        if record.msg == _SLOWAPI_REFUSAL:
            return False
        if record.msg == _SLOWAPI_STORE_DOWN:
            # slowapi logs it inside its ``except`` and leaves the exception out.
            self.store_failed()
            return False
        reported = str(reduce_foreign_record(record).msg)
        if (unwritten := self._due(reported)) is not None:
            logger.log(
                record.levelno,
                "Rate limiter reported a problem",
                exc_info=record.exc_info,
                extra={
                    "event": "rate_limiter_record",
                    "reported": reported,
                    "unwritten": unwritten,
                },
            )
        return False


_limiter_log = LimiterLog()


class FallbackLimiter(Limiter):
    """slowapi's limiter, which counts a request in memory whenever its store fails under it.

    slowapi moves to its fallback at the first failed count and repeats that one request, which
    can take it back to the store when a PING succeeds in between. The count of a request sent at
    the same time fails a moment later, finds the move made and raises. This class repeats either
    count once, in memory only. A request that cannot be counted there passes, so a failure of the
    limiter never answers a client. slowapi's own ``swallow_errors`` would let the second kind pass
    too, and is off.

    ``_check_request_limit``, ``_fallback_limiter``, ``_storage_dead`` and ``_exempt_routes``,
    which :func:`enforce_default_limits` reads, are private to slowapi. Every count, the
    decorator's and slowapi's own repeat included, goes through ``_check_request_limit``, so it
    is the one place to stand in.
    """

    # What the current thread is doing: a check runs from start to end in one thread.
    _check = threading.local()

    @override
    def limit(self, *args: Any, **kwargs: Any) -> Callable[..., Any]:
        """Decorate a route with a limit of its own, as slowapi does, counted off the loop.

        slowapi counts inside its wrapper of the route, which for a coroutine function runs on
        the event loop. Such a route is counted here first, in a store thread, and slowapi's
        wrapper skips a request that is marked as counted.

        :return: The decorator.
        """
        decorate = super().limit(*args, **kwargs)

        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            limited: Callable[..., Any] = decorate(func)
            if not inspect.iscoroutinefunction(func):
                return limited

            @functools.wraps(limited)
            async def counted_off_the_loop(*args: Any, **kwargs: Any) -> Any:
                request = kwargs.get("request")
                if (
                    self.enabled
                    and isinstance(request, Request)
                    and not getattr(request.state, "_rate_limiting_complete", False)
                ):
                    await run_in_store_thread(self._check_request_limit, request, func, False)
                    request.state._rate_limiting_complete = True
                return await limited(*args, **kwargs)

            return counted_off_the_loop

        return decorator

    @property
    @override
    def limiter(self) -> RateLimiter:
        """The counters in use: the store's, or those in memory while a count is repeated."""
        in_memory = cast("RateLimiter", self._fallback_limiter)
        counters = in_memory if getattr(self._check, "repeating", False) else super().limiter
        self._check.in_store = counters is not in_memory
        return counters

    @override
    def _check_request_limit(
        self,
        request: Request,
        endpoint_func: Callable[..., Any] | None,
        in_middleware: bool = True,
    ) -> None:
        """Count a request against its limits.

        :param request: The incoming request.
        :param endpoint_func: The route function.
        :param in_middleware: True for the default limits, false for the route's own.
        :raises RateLimitExceeded: When the client has used its allowance.
        """
        # slowapi reads it once the route has run, and sets it only for a request it has counted.
        request.state.view_rate_limit = None
        if getattr(self._check, "running", False):
            # slowapi's own repeat, from inside its ``except``.
            self._repeat_in_memory(request, endpoint_func, in_middleware)
            return
        failures_before = _limiter_log.failures
        self._check.running, self._check.in_store = True, False
        try:
            super()._check_request_limit(request, endpoint_func, in_middleware)
        except RateLimitExceeded:
            raise
        except Exception:
            self._repeat_in_memory(request, endpoint_func, in_middleware)
        finally:
            self._check.running = False
            # False after a repeat in memory, and for an exempt route, which counts nothing.
            if self._check.in_store:
                _limiter_log.store_counted(failures_before)
            elif self._storage_dead:
                _limiter_log.store_is_down()
            else:
                _limiter_log.write_store_change()

    def _repeat_in_memory(
        self, request: Request, endpoint_func: Callable[..., Any] | None, in_middleware: bool
    ) -> None:
        """Count a request whose count has just failed, without the store."""
        self._check.repeating, self._check.in_store = True, False
        try:
            super()._check_request_limit(request, endpoint_func, in_middleware)
        except RateLimitExceeded:
            raise
        except Exception:
            _limiter_log.write_uncounted()
        finally:
            self._check.repeating = False


def build_limiter(settings: Settings) -> Limiter:
    """Create the limiter, backed by Redis when configured.

    Uses ``settings.redis_url`` as the storage backend so counters are shared across
    replicas (M6); without it slowapi falls back to in-memory. The Redis client times out
    after 2 seconds on connect and on read, like the other Redis clients, so an unreachable
    store cannot hold a request. ``default_limits`` are set on the Limiter and applied by
    :func:`enforce_default_limits`, which ``create_app`` registers as an app-level dependency.
    ``in_memory_fallback`` keeps limiting working during a Redis outage: a store failure degrades
    to per-instance in-memory limits rather than disabling limiting entirely, and
    :class:`FallbackLimiter` keeps a failure from turning into a 500. Limiting is disabled only
    under the TESTING flag. :class:`LimiterLog` writes the start and the end of an outage.

    :param settings: Application settings.
    :return: A configured limiter.
    """
    limiter = FallbackLimiter(
        key_func=get_client_ip,
        enabled=not settings.testing,
        storage_uri=settings.redis_url or None,
        # A copy, because slowapi updates the dict it is given. It annotates the values as str.
        storage_options=dict(REDIS_TIMEOUTS),  # type: ignore[arg-type]
        default_limits=[LIMIT_DEFAULT, LIMIT_DEFAULT_BURST],
        in_memory_fallback_enabled=True,
        in_memory_fallback=[LIMIT_FALLBACK],
    )
    # The logger is one for every Limiter, and a second add of the same filter does nothing.
    limiter.logger.addFilter(_limiter_log)
    return limiter


async def enforce_default_limits(request: Request) -> None:
    """Count the request against the limiter's default limits for its client and path.

    Registered as a dependency of the whole app. It counts in a store thread, so a slow Redis
    never holds the event loop. As a dependency it sees the route FastAPI resolved, so
    ``@limiter.exempt`` routes count nothing, and it runs before the route's other
    dependencies. Such a route, and a limiter that is switched off, wait for no thread. Paths
    no route serves, and a body FastAPI refuses as malformed before any dependency runs, are
    not counted. It stays undecorated: slowapi's decorators mark the request as already
    limited, which would skip the route's own limit.

    :param request: The incoming request
    :raises RateLimitExceeded: When the client has used its allowance for this path
    """
    app_limiter = request.app.state.limiter
    endpoint = request.scope["endpoint"]
    name = f"{endpoint.__module__}.{endpoint.__name__}"
    if not app_limiter.enabled or name in app_limiter._exempt_routes:
        return
    await run_in_store_thread(
        app_limiter._check_request_limit, request, endpoint, in_middleware=True
    )


# Rate limiting is disabled only while the automated test suite runs (TESTING flag).
# Deployed profiles keep limiting enabled.
limiter = build_limiter(get_settings())

# Rate limit constants for different endpoint types
LIMIT_AUTH_ENDPOINTS = "5/minute"  # Login, register - strict to prevent brute-force
# A rate window, not a credential.
LIMIT_PWD_RESET = "3/minute"  # noqa: S105
LIMIT_STANDARD = "60/minute"  # Normal API endpoints
LIMIT_WRITE = "30/minute"  # Writes that also trigger a DB write plus recalculation
LIMIT_UPLOAD = "10/minute"  # File uploads - prevent abuse
LIMIT_PHOTO = "120/minute"  # Public photo proxy reads (browser-cached avatars)
LIMIT_ASSISTANT_CHAT = "20/minute"  # Every message costs model calls; the hourly cap is per user

_RATE_LIMIT_USER_ATTR = "rate_limit_user_id"


def bind_user_to_rate_limit(request: Request, user_id: UUID) -> None:
    """Record the signed-in user on the request for :func:`get_user_or_client_ip`.

    Call it from a route dependency that has resolved the user. slowapi's decorator reads
    its key only after FastAPI has resolved the route's dependencies, so a user bound by
    one is visible when the decorated route's limit is counted.

    :param request: The incoming request
    :param user_id: The authenticated user's id
    """
    setattr(request.state, _RATE_LIMIT_USER_ATTR, user_id)


def get_user_or_client_ip(request: Request) -> str:
    """Key a limit by the signed-in user, or by the client address when none is bound.

    Use it as ``key_func`` of a route limit whose route binds the user with
    :func:`bind_user_to_rate_limit`. A request with no bound user is keyed by its client
    address, so it never lands in one bucket shared by all such requests. The key holds the
    user's id and nothing else about them.

    :param request: The incoming request
    :return: ``user:<id>`` for a bound user, otherwise the client address
    """
    user_id = getattr(request.state, _RATE_LIMIT_USER_ATTR, None)
    if user_id is not None:
        return f"user:{user_id}"
    return get_client_ip(request)


def _retry_after_seconds(request: Request, exc: RateLimitExceeded) -> int:
    """Return the whole seconds until the throttled client's window closes.

    Reads the window from the limiter's store. When the request recorded no limit or
    the store cannot be read, answers with the full window length, the longest the
    wait can be.

    :param request: The throttled request
    :param exc: The rate-limit exception
    :return: Seconds to wait, at least 1
    """
    view_rate_limit = getattr(request.state, "view_rate_limit", None)
    if view_rate_limit is not None:
        limit, keys = view_rate_limit
        try:
            reset, _ = request.app.state.limiter.limiter.get_window_stats(limit, *keys)
            seconds: int = math.ceil(reset - time.time())
            return max(1, seconds)
        except Exception:
            logger.warning(
                "Rate limit window unreadable, answering with the full window",
                extra={"event": "rate_limit_window_unreadable"},
                exc_info=True,
            )
    return exc.limit.limit.get_expiry() if exc.limit else 1


def rate_limit_handler(request: Request, exc: RateLimitExceeded) -> Response:
    """Log a rate-limit violation, then delegate to the slowapi handler.

    Wraps slowapi's built-in ``_rate_limit_exceeded_handler`` so throttling
    events leave a trace. The dependency on slowapi's private handler is
    deliberate: the library documents this exact composition pattern.

    slowapi sets ``Retry-After`` only with ``headers_enabled``, which would also put
    ``X-RateLimit-*`` on every response, so the header is added here instead, unless
    slowapi already set it.

    :param request: The throttled request
    :param exc: The rate-limit exception
    :return: The slowapi 429 response, with ``Retry-After`` set
    """
    logger.warning(
        "Rate limit exceeded",
        extra={
            "event": "rate_limit_exceeded",
            "ip": get_client_ip(request),
            "path": request.url.path,
            "request_id": getattr(request.state, "request_id", None),
        },
    )
    response = _rate_limit_exceeded_handler(request, exc)
    if response.headers.get("Retry-After") is None:
        response.headers["Retry-After"] = str(_retry_after_seconds(request, exc))
    return response
