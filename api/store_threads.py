"""Run calls to Redis in threads of their own, off the event loop.

The Redis clients a request reaches are synchronous, and each waits for an answer as long as
``api/redis_timeouts.py`` allows. The calls that coroutines make run here, at most
``STORE_THREADS`` at once, and further ones queue. They take no worker thread from sync routes
and database work, while sync routes and dependencies that ask Redis themselves (sign-in,
refresh, logout) and the assistant's limits wait in ordinary worker threads.
"""

import functools
from collections.abc import Callable

import anyio.to_thread
from anyio import CapacityLimiter
from anyio.lowlevel import RunVar

STORE_THREADS = 40

# A limiter belongs to one event loop, and a process can run several, as the tests do.
_limiter: RunVar[CapacityLimiter] = RunVar("store_thread_limiter")


def _store_limiter() -> CapacityLimiter:
    limiter = _limiter.get(None)
    if limiter is None:
        limiter = CapacityLimiter(STORE_THREADS)
        _limiter.set(limiter)
    return limiter


async def run_in_store_thread[**P, T](func: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """Call a function that asks a store, in one of the threads kept for such calls.

    :param func: A blocking function. It runs from start to end in one thread.
    :param args: Its positional arguments.
    :param kwargs: Its keyword arguments.
    :return: What ``func`` returns.
    """
    call = functools.partial(func, *args, **kwargs)
    return await anyio.to_thread.run_sync(call, limiter=_store_limiter())
