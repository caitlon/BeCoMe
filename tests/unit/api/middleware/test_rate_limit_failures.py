"""Tests of what the log says when the rate limiter cannot count.

The limiter is the one ``build_limiter`` makes for a deployed service. The connection to its Redis
fails in the test, so nothing leaves the process, and the exceptions hold a marker.
"""

import logging
import uuid
from collections.abc import Callable, Iterator
from types import SimpleNamespace

import pytest
import redis
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from slowapi import Limiter

from api.logging_config import JsonLogFormatter, SafeTextFormatter
from api.middleware import rate_limit
from api.middleware.rate_limit import LimiterFailureFilter, build_limiter, enforce_default_limits
from tests.shared.helpers import captured_log_records

ADDRESS = "203.0.113.5"
MARKER = f"sentinel-{uuid.uuid4().hex}"


def _raise(error: type[Exception], text: str) -> Callable[..., None]:
    """Return a function that raises a new exception on every call.

    Sentry sends one exception object once, so raising the same one again would hide a repeat.
    """

    def fail(*_args: object, **_kwargs: object) -> None:
        raise error(text)

    return fail


@pytest.fixture
def records() -> Iterator[list[logging.LogRecord]]:
    """The records of the application's limiter logger."""
    with captured_log_records("api.ratelimit") as found:
        yield found


@pytest.fixture
def failures(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A filter that has written nothing yet, in the place of the one for the process."""
    slowapi_logger = logging.getLogger("slowapi")
    before = slowapi_logger.filters[:]
    fresh = LimiterFailureFilter()
    slowapi_logger.filters.clear()
    monkeypatch.setattr(rate_limit, "_limiter_failures", fresh)
    yield
    slowapi_logger.filters[:] = before


@pytest.fixture
def limiter(failures: None, monkeypatch: pytest.MonkeyPatch) -> Limiter:
    """The limiter of a deployed service whose Redis refuses every connection."""
    refuse = _raise(redis.ConnectionError, f"Error 61 connecting to {MARKER}:6379")
    monkeypatch.setattr("redis.connection.Connection.connect", refuse)
    settings = SimpleNamespace(testing=False, redis_url="redis://store.test:6379/0")
    return build_limiter(settings)


@pytest.fixture
def client(limiter: Limiter) -> TestClient:
    """An application that counts the default limits of the limiter on every route."""
    app = FastAPI(dependencies=[Depends(enforce_default_limits)])
    app.state.limiter = limiter

    @app.get("/ping")
    def ping(request: Request) -> dict[str, str]:
        return {}

    return TestClient(app, client=(ADDRESS, 50000))


def _lines(records: list[logging.LogRecord]) -> str:
    """Return what the console, the JSON log and the drain write for the records."""
    formatters = (JsonLogFormatter(), SafeTextFormatter("%(levelname)s %(message)s"))
    return "\n".join(formatter.format(record) for record in records for formatter in formatters)


class TestAStoreThatIsDown:
    """An outage of the store is one record, whatever the traffic."""

    def test_the_fallback_is_logged_once_with_the_type_of_the_error(self, client, records):
        """
        GIVEN a limiter whose Redis refuses every connection
        WHEN one client sends ten requests
        THEN each passes, and one WARNING says that the store is down and why
        AND it holds neither the client's address nor the text of the error
        """
        statuses = {client.get("/ping").status_code for _ in range(10)}

        assert statuses == {200}
        (record,) = records
        assert (record.levelno, record.event) == (logging.WARNING, "rate_limit_store_down")
        written = _lines(records)
        assert "redis.exceptions.ConnectionError" in written
        assert ADDRESS not in written
        assert MARKER not in written

    def test_a_fallback_that_fails_too_is_an_error_of_its_own(
        self, client, limiter, records, monkeypatch
    ):
        """
        GIVEN a limiter whose Redis is down and whose store in memory raises as well
        WHEN one client sends ten requests
        THEN each passes without a limit, and one ERROR says so, with the type of the error
        AND it holds neither the client's address nor the text of the error
        """
        broken = _raise(RuntimeError, f"{MARKER} for {ADDRESS}")
        monkeypatch.setattr(limiter._fallback_storage, "incr", broken)

        statuses = {client.get("/ping").status_code for _ in range(10)}

        assert statuses == {200}
        assert [(record.levelno, record.event) for record in records] == [
            (logging.WARNING, "rate_limit_store_down"),
            (logging.ERROR, "rate_limit_unavailable"),
        ]
        written = _lines(records)
        assert "RuntimeError" in written
        assert ADDRESS not in written
        assert MARKER not in written

    def test_a_request_without_a_limit_is_one_sentry_event(
        self, sentry_events, client, limiter, monkeypatch
    ):
        """
        GIVEN Sentry started by the app's own initialisation, and a limiter that cannot count
        WHEN one client sends ten requests
        THEN Sentry gets one event, titled by the application's record
        AND nothing it gets holds the client's address or the text of the error
        """
        broken = _raise(RuntimeError, f"{MARKER} for {ADDRESS}")
        monkeypatch.setattr(limiter._fallback_storage, "incr", broken)

        for _ in range(10):
            client.get("/ping")

        kept = sentry_events()
        (event,) = kept.items("event")
        assert event["logger"] == "api.ratelimit"
        assert event["extra"]["event"] == "rate_limit_unavailable"
        # The failure of the store in memory, raised while the one of Redis was handled.
        chain = {value["type"]: value["value"] for value in event["exception"]["values"]}
        assert chain == {"RuntimeError": "", "ConnectionError": ""}
        sent = kept.serialized()
        assert ADDRESS not in sent
        assert MARKER not in sent


class TestLimiterFailureFilter:
    """The filter on slowapi's logger writes each kind of failure once in an interval."""

    @staticmethod
    def _logger(
        clock: Callable[[], float], seen: list[logging.LogRecord] | None = None
    ) -> logging.Logger:
        """Return a logger with the filter; ``seen`` gets the records that reach its handler."""
        logger = logging.Logger("slowapi")
        logger.addFilter(LimiterFailureFilter(clock))
        handler = logging.Handler()
        handler.emit = ([] if seen is None else seen).append  # type: ignore[method-assign]
        logger.addHandler(handler)
        return logger

    def test_a_long_outage_writes_one_record_a_minute_that_counts_the_rest(self, records):
        """
        GIVEN a failure on every request, 50 a second for two and a half minutes
        WHEN the filter sees slowapi's records
        THEN three are written, and each says how many were held back before it
        """
        now = [0.0]
        logger = self._logger(lambda: now[0])

        for second in range(150):
            now[0] = float(second)
            for _ in range(50):
                logger.error("Failed to rate limit. Swallowing error")

        assert [record.unwritten for record in records] == [0, 2999, 2999]

    def test_two_kinds_of_failure_do_not_hold_each_other_back(self, records):
        """
        GIVEN one moment
        WHEN slowapi reports a fallback, a limit it could not count and two problems of other kinds
        THEN all four are written
        """
        logger = self._logger(lambda: 0.0)

        logger.warning("Rate limit storage unreachable - falling back to in-memory storage")
        logger.error("Failed to rate limit. Swallowing error")
        logger.error("Skipping limit: %s. Empty value found in parameters.", MARKER)
        logger.error("failed to load ratelimit for view function %s (%s)", MARKER, ValueError())

        assert [record.event for record in records] == [
            "rate_limit_store_down",
            "rate_limit_unavailable",
            "rate_limiter_record",
            "rate_limiter_record",
        ]

    def test_a_record_it_does_not_know_is_written_without_its_values(self, records):
        """
        GIVEN a record of slowapi that is neither of the two failures
        WHEN the filter sees it
        THEN the application's record keeps the level and the exception and names slowapi's
             template, and no value is in it
        AND slowapi's own record goes no further
        """
        seen: list[logging.LogRecord] = []
        logger = self._logger(lambda: 0.0, seen)

        try:
            raise LookupError(MARKER)
        except LookupError:
            logger.warning("Skipping limit: %s. Empty value found.", MARKER, exc_info=True)

        (record,) = records
        assert (record.levelno, record.event) == (logging.WARNING, "rate_limiter_record")
        assert record.reported.startswith("Skipping limit: %s. Empty value found. [")
        written = _lines(records)
        assert "LookupError" in written
        assert MARKER not in written
        assert seen == []

    def test_a_refused_request_is_left_to_the_record_of_the_429(self, failures, records):
        """
        GIVEN a limiter that allows one request a minute
        WHEN a client sends two
        THEN slowapi's own record of the refusal is not repeated, and it reaches no handler
        """
        limiter = build_limiter(SimpleNamespace(testing=False, redis_url=""))
        app = FastAPI()
        app.state.limiter = limiter
        app.add_exception_handler(
            rate_limit.RateLimitExceeded,
            rate_limit.rate_limit_handler,  # type: ignore[arg-type]
        )

        @app.get("/ping")
        @limiter.limit("1/minute")
        def ping(request: Request) -> dict[str, str]:
            return {}

        client = TestClient(app, client=(ADDRESS, 50000))
        with captured_log_records("slowapi") as library:
            statuses = [client.get("/ping").status_code for _ in range(2)]

        assert statuses == [200, 429]
        assert [record.event for record in records] == ["rate_limit_exceeded"]
        assert library == []

    def test_a_record_below_warning_passes_as_before(self, records):
        """
        GIVEN a record of slowapi at INFO
        WHEN the filter sees it
        THEN it goes on to slowapi's own handlers, and the application writes nothing
        """
        seen: list[logging.LogRecord] = []
        logger = self._logger(lambda: 0.0, seen)

        logger.info("Rate limit storage recovered")

        assert [record.getMessage() for record in seen] == ["Rate limit storage recovered"]
        assert records == []
