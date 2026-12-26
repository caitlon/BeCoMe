"""Check that a worker-thread call gives back the database connection it took.

FastAPI runs each sync dependency, the sync route and the validation of its answer as separate
worker-thread calls on one request session. A connection that one of them keeps stays out while
the next waits for a thread, and requests that wait for a connection can hold every thread.

Every call that goes through ``anyio.to_thread.run_sync`` is watched, and one that ends with a
connection it took still out is recorded by the name of its function. Out of scope: a connection
taken on the event loop or in a thread of another kind.
"""

import functools
import threading
from collections.abc import Callable
from typing import Any

import anyio.to_thread
from sqlalchemy import Engine, event

_INSTALLED_MARK = "_become_connection_guard"
# The pool records that the call running in this thread took and has not returned.
_call = threading.local()

# One name for each call that kept a connection and that no test has reported yet.
violations: list[str] = []


def _on_checkout(_dbapi: object, record: object, _proxy: object) -> None:
    if (taken := getattr(_call, "taken", None)) is not None:
        taken.append(record)


def _on_checkin(_dbapi: object, record: object) -> None:
    if (taken := getattr(_call, "taken", None)) and record in taken:
        taken.remove(record)


def _name(func: Callable[..., Any]) -> str:
    """Name the function of a call, never its arguments, which can hold a password hash."""
    while isinstance(func, functools.partial):
        # FastAPI hands a sync endpoint to a runner of its own, as ``function``.
        func = func.keywords.get("function", func.func)
    named = func if hasattr(func, "__qualname__") else type(func)
    return f"{named.__module__}.{named.__qualname__}"


def install() -> None:
    """Watch every worker-thread call, for the rest of the process.

    A violation is kept, not raised, so that code under test cannot swallow it.
    """
    run_sync = anyio.to_thread.run_sync
    if hasattr(run_sync, _INSTALLED_MARK):
        return

    @functools.wraps(run_sync)
    async def watched_run_sync(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        def watched(*call_args: Any) -> Any:
            _call.taken = []
            try:
                return func(*call_args)
            finally:
                if _call.taken:
                    violations.append(_name(func))
                _call.taken = None

        return await run_sync(watched, *args, **kwargs)

    event.listen(Engine, "checkout", _on_checkout)
    event.listen(Engine, "checkin", _on_checkin)
    setattr(watched_run_sync, _INSTALLED_MARK, True)
    anyio.to_thread.run_sync = watched_run_sync


def take_violations() -> list[str]:
    """Return the violations recorded since the last call, each once, and forget them."""
    found = list(dict.fromkeys(violations))
    violations.clear()
    return found
