"""Tests of what the log says when the rate limiter cannot count.

The limiter is the one ``build_limiter`` makes for a deployed service. The connection to its Redis
fails in the test, so nothing leaves the process, and the exceptions hold a marker.
"""

import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import redis
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from slowapi import Limiter, extension

from api.logging_config import JsonLogFormatter, SafeTextFormatter
from api.middleware import rate_limit
from api.middleware.rate_limit import LimiterLog, build_limiter, enforce_default_limits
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
def clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[float]]:
    """The time of a log that has written nothing yet, in the place of the one for the process."""
    slowapi_logger = logging.getLogger("slowapi")
    before = slowapi_logger.filters[:]
    now = [0.0]
    slowapi_logger.filters.clear()
    monkeypatch.setattr(rate_limit, "_limiter_log", LimiterLog(lambda: now[0]))
    yield now
    slowapi_logger.filters[:] = before


@pytest.fixture
def limiter(clock: list[float], monkeypatch: pytest.MonkeyPatch) -> Limiter:
    """The limiter of a deployed service whose Redis refuses every connection."""
    refuse = _raise(redis.ConnectionError, f"Error 61 connecting to {MARKER}:6379")
    monkeypatch.setattr("redis.connection.Connection.connect", refuse)
    settings = SimpleNamespace(testing=False, redis_url="redis://store.test:6379/0")
    return build_limiter(settings)


@pytest.fixture
def client(limiter: Limiter) -> TestClient:
    """An application with a route under the default limits, a limited and an exempt one."""
    app = FastAPI(dependencies=[Depends(enforce_default_limits)])
    app.state.limiter = limiter

    @app.get("/ping")
    def ping(request: Request) -> dict[str, str]:
        return {}

    @app.get("/limited")
    @limiter.limit("5/minute")
    def limited(request: Request) -> dict[str, str]:
        return {}

    @app.get("/exempt")
    @limiter.exempt
    def exempt(request: Request) -> dict[str, str]:
        return {}

    return TestClient(app, client=(ADDRESS, 50000))


def _count_here(client: TestClient, path: str = "/ping") -> None:
    """Count a request to a route in the thread of the test, where a client would use another."""
    (route,) = [route for route in client.app.routes if route.path == path]
    scope = {"type": "http", "method": "GET", "path": path, "headers": []}
    scope |= {"client": (ADDRESS, 50000), "app": client.app, "endpoint": route.endpoint}
    enforce_default_limits(Request(scope))


def _events(records: list[logging.LogRecord]) -> list[str]:
    return [record.event for record in records]


def _lines(records: list[logging.LogRecord]) -> str:
    """Return what the console, the JSON log and the drain write for the records."""
    formatters = (JsonLogFormatter(), SafeTextFormatter("%(levelname)s %(message)s"))
    return "\n".join(formatter.format(record) for record in records for formatter in formatters)


class TestAStoreThatIsDown:
    """An outage of the store counts every request in memory and is one record."""

    def test_a_failed_count_is_repeated_in_memory_also_when_a_ping_succeeds_in_between(
        self, client, limiter, records, monkeypatch
    ):
        """
        GIVEN a store that answers every PING and takes two seconds to fail each write
        WHEN one client sends a request
        THEN the store gets one write, the request is counted once in memory
        AND the log has the start of the outage and no end
        """
        now = [time.time() + 3600]
        writes: list[str] = []

        def time_out(key: str, *_args: object, **_kwargs: object) -> int:
            writes.append(key)
            now[0] += 2
            raise redis.TimeoutError(MARKER)

        monkeypatch.setattr("slowapi.extension.time", SimpleNamespace(time=lambda: now[0]))
        monkeypatch.setattr(limiter._storage, "check", lambda: True)
        monkeypatch.setattr(limiter._storage, "incr", time_out)

        status = client.get("/ping").status_code

        assert status == 200
        assert len(writes) == 1
        # Both default limits, because slowapi took the store for recovered.
        assert sorted(limiter._fallback_storage.storage.values()) == [1, 1]
        assert _events(records) == ["rate_limit_store_down"]

    @pytest.mark.parametrize(
        ("path", "dropped"), [("/ping", "/300/1/minute"), ("/limited", "/5/1/minute")]
    )
    def test_every_request_in_flight_when_the_store_drops_is_counted(
        self, client, limiter, records, monkeypatch, path, dropped
    ):
        """
        GIVEN eight requests whose count reaches the store at the same moment
        WHEN the store fails for all of them, at a default limit or at the route's own
        THEN each is counted once in the memory of the process, and none is reported as uncounted
        """
        together = threading.Barrier(8, timeout=30)

        def drop(key: str, *_args: object, **_kwargs: object) -> int:
            if key.endswith(dropped):
                together.wait()
                raise redis.ConnectionError(MARKER)
            return 1

        monkeypatch.setattr(limiter._storage, "incr", drop)

        with ThreadPoolExecutor(8) as pool:
            statuses = list(pool.map(lambda _: client.get(path).status_code, range(8)))

        assert statuses == [200] * 8
        assert sum(limiter._fallback_storage.storage.values()) == 8
        assert _events(records) == ["rate_limit_store_down"]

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
        WHEN one client sends ten requests, half of them to a route with a limit of its own
        THEN each passes without a limit, and one ERROR says so, with the type of the error
        AND it holds neither the client's address nor the text of the error
        """
        broken = _raise(RuntimeError, f"{MARKER} for {ADDRESS}")
        monkeypatch.setattr(limiter._fallback_storage, "incr", broken)

        statuses = {client.get(path).status_code for path in ("/ping", "/limited") * 5}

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


class TestTheEndOfAnOutage:
    """The log says where the limits are counted, also when the store comes and goes."""

    @staticmethod
    def _switch(limiter: Limiter, monkeypatch: pytest.MonkeyPatch, *, up: bool) -> None:
        """Let the store answer or fail, at a time when slowapi looks at it again."""
        count = (lambda *_args, **_kwargs: 1) if up else _raise(redis.ConnectionError, MARKER)
        monkeypatch.setattr(limiter._storage, "incr", count)
        monkeypatch.setattr(limiter._storage, "check", lambda: up)
        later = extension.time.time() + 3600
        monkeypatch.setattr("slowapi.extension.time", SimpleNamespace(time=lambda: later))

    def test_an_outage_leaves_a_record_for_its_start_and_one_for_its_end(
        self, client, limiter, records, monkeypatch
    ):
        """
        GIVEN a store that was down for one request
        WHEN it answers again and more requests come
        THEN one WARNING tells the start and one INFO record the end
        """
        client.get("/ping")
        self._switch(limiter, monkeypatch, up=True)

        for _ in range(5):
            client.get("/ping")

        assert [(record.levelno, record.event) for record in records] == [
            (logging.WARNING, "rate_limit_store_down"),
            (logging.INFO, "rate_limit_store_recovered"),
        ]

    def test_a_thread_that_repeated_a_count_in_memory_counts_in_the_store_again(
        self, client, limiter, records, monkeypatch
    ):
        """
        GIVEN a thread whose count failed in the store and was repeated in memory
        WHEN the store is back and the same thread counts another request
        THEN that request is counted in the store
        """

        _count_here(client)
        self._switch(limiter, monkeypatch, up=True)
        writes: list[str] = []
        monkeypatch.setattr(
            limiter._storage, "incr", lambda key, *_a, **_k: writes.append(key) or 1
        )

        _count_here(client)

        assert len(writes) == 2
        assert _events(records) == ["rate_limit_store_down", "rate_limit_store_recovered"]

    def test_a_request_without_a_limit_says_nothing_about_the_store(
        self, client, limiter, records, monkeypatch
    ):
        """
        GIVEN a thread that counted in the store and then served a route without a limit
        WHEN the store fails for another thread and the first one serves that route again
        THEN nothing was written before, and then the start of the outage and no end
        """
        self._switch(limiter, monkeypatch, up=True)
        _count_here(client)
        _count_here(client, "/exempt")
        assert records == []
        self._switch(limiter, monkeypatch, up=False)
        client.get("/ping")

        _count_here(client, "/exempt")

        assert _events(records) == ["rate_limit_store_down"]

    def test_an_end_that_was_held_back_is_written_by_a_later_count(
        self, client, limiter, records, monkeypatch, clock
    ):
        """
        GIVEN a second outage that ends less than a minute after the end of the first was written
        WHEN a request is counted in the store once that minute is over
        THEN that request writes the end of the second outage
        """
        for second, up in [(0.0, False), (50.0, True), (60.0, False), (61.0, True)]:
            clock[0] = second
            self._switch(limiter, monkeypatch, up=up)
            client.get("/ping")
        start_and_end = ["rate_limit_store_down", "rate_limit_store_recovered"]
        assert _events(records) == [*start_and_end, "rate_limit_store_down"]

        clock[0] = 110.0
        client.get("/ping")

        assert _events(records) == start_and_end * 2

    def test_a_second_outage_within_the_minute_is_written_later_if_it_lasts(
        self, client, limiter, records, monkeypatch, clock
    ):
        """
        GIVEN an outage that began and ended, both written
        WHEN the store goes down again in the same minute and stays down
        THEN nothing is written until the minute is over, and then the next request writes it
        """
        client.get("/ping")
        for up in (True, False):
            self._switch(limiter, monkeypatch, up=up)
            client.get("/ping")
        clock[0] = 59.0
        client.get("/ping")
        assert _events(records) == ["rate_limit_store_down", "rate_limit_store_recovered"]

        clock[0] = 60.0
        client.get("/ping")

        assert _events(records)[2:] == ["rate_limit_store_down"]

    def test_a_store_that_answers_a_ping_and_refuses_to_write_has_not_recovered(
        self, client, limiter, records, monkeypatch, clock
    ):
        """
        GIVEN a store that refuses every write and answers every PING
        WHEN a client sends a request every two seconds for five minutes, each followed by one to a
             route without a limit
        THEN slowapi returns to the store again and again, and every request is counted in memory
        AND the log has the start of the outage only
        """
        self._switch(limiter, monkeypatch, up=False)
        start = time.time() + 3600
        monkeypatch.setattr(
            "slowapi.extension.time", SimpleNamespace(time=lambda: start + clock[0])
        )
        returns: list[bool] = []
        monkeypatch.setattr(limiter._storage, "check", lambda: not returns.append(True))

        for second in range(0, 300, 2):
            clock[0] = float(second)
            client.get("/ping")
            client.get("/exempt")

        assert len(returns) > 100
        assert _events(records) == ["rate_limit_store_down"]

    def test_a_count_that_ends_after_the_store_has_dropped_is_no_end_of_the_outage(
        self, client, limiter, records, monkeypatch
    ):
        """
        GIVEN a request whose count the store has taken, and whose answer is still on its way
        WHEN the store fails for another request before that answer arrives
        THEN the log has the start of the outage and no end
        """
        waiting = [True]

        def count(*_args: object, **_kwargs: object) -> int:
            if not waiting:
                raise redis.ConnectionError(MARKER)
            waiting.clear()
            with ThreadPoolExecutor(1) as pool:
                pool.submit(client.get, "/ping").result()
            return 1

        monkeypatch.setattr(limiter._storage, "incr", count)
        # One limit, so the answer that was on its way is the last count of its request.
        monkeypatch.setattr(limiter, "_default_limits", limiter._default_limits[:1])

        client.get("/ping")

        assert _events(records) == ["rate_limit_store_down"]

    def test_a_log_that_missed_the_start_of_an_outage_is_put_right_by_a_later_request(
        self, client, limiter, records, clock
    ):
        """
        GIVEN a store that is down, and a log that took a count for the end of the outage
        WHEN requests go on being counted in memory
        THEN the log says again that the store is down, once the minute is over
        """
        client.get("/ping")
        rate_limit._limiter_log.store_counted(rate_limit._limiter_log.failures)
        client.get("/ping")
        assert _events(records) == ["rate_limit_store_down", "rate_limit_store_recovered"]

        clock[0] = 60.0
        client.get("/ping")

        assert _events(records)[2:] == ["rate_limit_store_down"]

    def test_a_store_that_comes_and_goes_every_second_writes_two_records_a_minute(self, records):
        """
        GIVEN a store that fails and counts again every second for two and a half minutes
        WHEN the log is told of each change
        THEN it writes one start and one end a minute, and each counts the ones held back
        """
        now = [0.0]
        log = LimiterLog(lambda: now[0])

        for second in range(150):
            now[0] = float(second)
            log.store_failed()
            log.store_counted(log.failures)

        pair = ["rate_limit_store_down", "rate_limit_store_recovered"]
        assert _events(records) == pair * 3
        assert [record.unwritten for record in records] == [0, 0, 59, 59, 59, 59]


class TestLimiterLog:
    """The filter on slowapi's logger writes each kind of record once in an interval."""

    @staticmethod
    def _logger(
        clock: Callable[[], float], seen: list[logging.LogRecord] | None = None
    ) -> logging.Logger:
        """Return a logger with the filter; ``seen`` gets the records that reach its handler."""
        logger = logging.Logger("slowapi")
        logger.addFilter(LimiterLog(clock))
        handler = logging.Handler()
        handler.emit = ([] if seen is None else seen).append  # type: ignore[method-assign]
        logger.addHandler(handler)
        return logger

    def test_a_long_outage_writes_one_record_a_minute_that_counts_the_rest(self, records):
        """
        GIVEN a request that cannot be counted 50 times a second for two and a half minutes
        WHEN each is reported
        THEN three records are written, and each says how many were held back before it
        """
        now = [0.0]
        log = LimiterLog(lambda: now[0])

        for second in range(150):
            now[0] = float(second)
            for _ in range(50):
                log.write_uncounted()

        assert [record.unwritten for record in records] == [0, 2999, 2999]

    def test_two_kinds_of_failure_do_not_hold_each_other_back(self, records):
        """
        GIVEN one moment
        WHEN slowapi reports a fallback and two problems of other kinds
        THEN all three are written
        """
        logger = self._logger(lambda: 0.0)

        logger.warning("Rate limit storage unreachable - falling back to in-memory storage")
        logger.error("Skipping limit: %s. Empty value found in parameters.", MARKER)
        logger.error("failed to load ratelimit for view function %s (%s)", MARKER, ValueError())

        assert [record.event for record in records] == [
            "rate_limit_store_down",
            "rate_limiter_record",
            "rate_limiter_record",
        ]

    def test_a_record_it_does_not_know_is_written_without_its_values(self, records):
        """
        GIVEN a record of slowapi that tells no outage and no refusal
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

    def test_a_refused_request_is_left_to_the_record_of_the_429(self, clock, records):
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
        assert sum(limiter._storage.storage.values()) == 2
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

        logger.info("Storage has been reset and all limits cleared")

        assert len(seen) == 1
        assert records == []
