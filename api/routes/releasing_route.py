"""The route class of the routers whose routes use a database service."""

import functools
import inspect
from collections.abc import Callable
from typing import Any

from fastapi.routing import APIRoute

from api.services.base import BaseService


def _releasing(endpoint: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap a sync endpoint to release the connection of its services before it returns.

    :param endpoint: The route function.
    :return: The function with the same signature and name, for FastAPI to call.
    """

    @functools.wraps(endpoint)
    def released(*args: Any, **kwargs: Any) -> Any:
        try:
            return endpoint(*args, **kwargs)
        finally:
            for value in kwargs.values():
                if isinstance(value, BaseService):
                    value.release_connection()

    return released


class ReleasingRoute(APIRoute):
    """A route whose sync endpoint gives the database connection back in the call that used it.

    FastAPI validates the answer of a sync endpoint in a second worker-thread call. A connection
    the endpoint keeps is out until that call gets a thread, and requests that wait for a
    connection can hold every one. The endpoint therefore returns its answer already built,
    because what it loaded is detached afterwards.

    A coroutine endpoint is left as it is: it releases in each call it sends to a thread, as
    ``_run_and_release`` in ``api/routes/auth.py`` does.

    :param path: Path of the route.
    :param endpoint: The route function.
    :param kwargs: The other arguments of :class:`~fastapi.routing.APIRoute`.
    """

    def __init__(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
        if not inspect.iscoroutinefunction(endpoint):
            endpoint = _releasing(endpoint)
        super().__init__(path, endpoint, **kwargs)
