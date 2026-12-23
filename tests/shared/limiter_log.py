"""A log of the rate limiter's own for a test that takes its store down."""

import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from unittest.mock import patch

from api.middleware import rate_limit


@contextmanager
def own_limiter_log(clock: Callable[[], float] = time.monotonic) -> Iterator[None]:
    """Give the limiters built inside a log that has written nothing yet.

    The application has one for the process, and it remembers that the store is down: an outage in
    one test would make the first count of a later one write the end of it.

    :param clock: The time the log reads.
    """
    slowapi_logger = logging.getLogger("slowapi")
    before = slowapi_logger.filters[:]
    slowapi_logger.filters.clear()
    try:
        with patch.object(rate_limit, "_limiter_log", rate_limit.LimiterLog(clock)):
            yield
    finally:
        slowapi_logger.filters[:] = before
