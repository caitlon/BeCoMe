"""Tests that a library's log record leaves the process without the values put into it.

Each marker is built at run time, so a source line shown in a traceback cannot hold it.
"""

import asyncio
import gc
import json
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import patch

import pytest
import sentry_sdk

from api.config import Environment, Settings
from api.observability.foreign_records import reduce_foreign_record
from api.observability.logging_config import (
    _EXTERNAL_LOG_LEVELS,
    setup_logging,
    use_safe_last_resort,
)


def _marker() -> str:
    return f"sentinel-{uuid.uuid4().hex}"


def _record(name: str, msg: Any, *args: Any, **fields: Any) -> logging.LogRecord:
    """Build a record as a logger does, with ``fields`` set on it afterwards."""
    record = logging.LogRecord(name, logging.WARNING, "/lib/client.py", 12, msg, args, None)
    vars(record).update(fields)
    return record


def _withheld(text: str = "Library message withheld") -> str:
    return f"{text} [client:12]"


@contextmanager
def _last_resort_in_use() -> Iterator[None]:
    """Make the last-resort handler safe and let it write.

    It writes only when a record finds no handler, and pytest puts its own on the root logger for
    the time of each test.
    """
    root = logging.getLogger()
    handlers, root.handlers = root.handlers, []
    use_safe_last_resort()
    try:
        yield
    finally:
        root.handlers = handlers


@pytest.fixture
def loggers() -> Iterator[None]:
    """Leave the loggers ``setup_logging`` configures and the last-resort handler as found."""
    names = ["api", *_EXTERNAL_LOG_LEVELS]
    saved = [(logging.getLogger(n), logging.getLogger(n).handlers[:]) for n in names]
    state = [(logger, logger.level, logger.propagate) for logger, _ in saved]
    last_resort = logging.lastResort
    assert last_resort is not None
    formatter, filters = last_resort.formatter, last_resort.filters[:]
    root = logging.getLogger()
    was_on_root = last_resort in root.handlers
    try:
        yield
    finally:
        if not was_on_root:
            root.removeHandler(last_resort)
        for logger, handlers in saved:
            logger.handlers = handlers
        for logger, level, propagate in state:
            logger.setLevel(level)
            logger.propagate = propagate
        last_resort.setFormatter(formatter)
        last_resort.filters = filters


class TestReducedRecord:
    """What is left of a library's record, whatever shape it has."""

    @pytest.mark.parametrize(
        ("msg", "args", "expected"),
        [
            ("failed: %s", ("secret",), _withheld("failed: %s")),
            ("failed: %(why)s", ({"why": "secret"},), _withheld("failed: %(why)s")),
            ("failed: %s\nsecret %s", ("a", "b"), _withheld("failed: %s")),
            ("failed: %s", (ValueError("secret"),), f"{_withheld('failed: %s')} (ValueError)"),
            ("%(e)s", ({"e": KeyError("secret")},), f"{_withheld('%(e)s')} (KeyError)"),
            ("failed: secret", (), _withheld()),
            ("first\nsecret", (), _withheld()),
            ("\nsecret %s", ("a",), _withheld()),
            ("", ("a",), _withheld()),
            (ValueError("secret"), (), f"{_withheld()} (ValueError)"),
            (ValueError("secret %s"), ("a",), f"{_withheld()} (ValueError)"),
        ],
    )
    def test_the_message_is_the_template_or_a_literal(self, msg, args, expected):
        """
        GIVEN a record of a library with a template and arguments, or with finished text
        WHEN it is reduced
        THEN only the first line of a template stays, with the place in the library
        AND the original record is unchanged, since other handlers receive it
        """
        record = _record("some_library", msg, *args)
        before = dict(vars(record))

        reduced = reduce_foreign_record(record)

        assert reduced.getMessage() == expected
        assert (reduced.name, reduced.levelno) == ("some_library", logging.WARNING)
        assert vars(record) == before

    def test_the_extra_fields_go_and_the_request_context_stays(self):
        """
        GIVEN a library's record with an extra field, a cached traceback and the request context
        WHEN it is reduced
        THEN the context stays and the rest is gone
        """
        record = _record(
            "some_library",
            "x",
            target="secret",
            request_id="r1",
            user_id="u1",
            exc_text="secret",
            message="secret",
        )

        reduced = reduce_foreign_record(record)

        assert "secret" not in repr(vars(reduced))
        assert (reduced.request_id, reduced.user_id) == ("r1", "u1")

    def test_the_stack_of_the_call_stays(self):
        """
        GIVEN a library's record that asked for the stack, which holds code lines only
        WHEN it is reduced
        THEN the stack stays
        """
        record = _record("some_library", "x", stack_info="Stack (most recent call last):")

        assert reduce_foreign_record(record).stack_info == "Stack (most recent call last):"

    @pytest.mark.parametrize(
        "name", ["api", "api.request", "uvicorn.error", "sqlalchemy.engine.Engine"]
    )
    def test_the_applications_and_the_readable_records_are_untouched(self, name):
        """
        GIVEN a record of the application or of a logger listed as readable
        WHEN the filter gets it
        THEN the same object comes back
        """
        record = _record(name, "text %s", "value", field=1)

        assert reduce_foreign_record(record) is record

    def test_a_line_of_the_server_about_a_client_is_reduced(self):
        """
        GIVEN the server's readable logger
        WHEN it logs the target of a client's WebSocket request
        THEN the target is gone, and a line of the same module without a value stays
        """
        where = "/lib/uvicorn/protocols/websockets/websockets_impl.py"
        line = _record("uvicorn.error", '%s - "WebSocket %s" 403', "address", "/x?token=secret")
        fixed = _record("uvicorn.error", "Exception in ASGI application")
        line.pathname = fixed.pathname = where

        assert reduce_foreign_record(line).getMessage() == _withheld('%s - "WebSocket %s" 403')
        assert reduce_foreign_record(fixed) is fixed

    @pytest.mark.parametrize("name", ["root", "apiary", "uvicorn", "uvicorn.errors", "asyncio"])
    def test_a_similar_name_is_reduced(self, name):
        """
        GIVEN a logger whose name only resembles a listed one
        WHEN its record is reduced
        THEN the value is gone
        """
        assert reduce_foreign_record(_record(name, "secret")).getMessage() == _withheld()


@pytest.mark.usefixtures("loggers")
class TestLogHandlers:
    """Every handler the application sets up writes the reduced record."""

    @pytest.mark.parametrize("railway", [None, "dev"])
    def test_the_stream_the_file_and_the_drain(self, tmp_path, capsys, railway):
        """
        GIVEN logging configured with a file and the drain, in the text and the JSON form
        WHEN a library logs a value as an argument and as an extra field
        THEN each of the three outputs has the template and none has the value
        """
        marker = _marker()
        log_file = tmp_path / "api.log"
        settings = Settings.model_construct(
            environment=Environment.DEV,
            railway_environment_name=railway,
            debug=False,
            log_level="INFO",
            log_file=str(log_file),
            betterstack_source_token="a-source-token",
            betterstack_ingesting_host="in.example.com",
        )
        setup_logging(settings)
        logger = logging.getLogger("httpx")
        drain = logger.handlers[-1]

        # The worker thread is what sends; without it the frame stays in the handler's queue.
        with patch.object(drain, "ensure_flush_thread_alive"):
            logger.warning("retry after %s", marker, extra={"target": {"url": marker}})

        frame = json.dumps(drain.pipe.get_nowait())
        for written in (capsys.readouterr().err, log_file.read_text(), frame):
            assert "retry after %s [test_foreign_records:" in written
            assert marker not in written

    def test_a_logger_without_a_handler(self, capsys):
        """
        GIVEN a library whose logger nobody configured, and the safe last-resort handler
        WHEN it logs an exception with its text in the message
        THEN stderr has the template and the exception's type, without the text
        """
        marker = _marker()

        try:
            raise ValueError(marker)
        except ValueError as exc:
            with _last_resort_in_use():
                logging.getLogger("some_library").warning("lost %r", exc, exc_info=True)

        err = capsys.readouterr().err
        assert "lost %r [test_foreign_records:" in err
        assert err.rstrip().endswith("ValueError")
        assert marker not in err


@pytest.mark.usefixtures("loggers")
class TestRootLogger:
    """No library can give the root logger a handler that prints records in full."""

    def test_basic_config_of_a_library_adds_nothing(self, capsys):
        """
        GIVEN the safe last-resort handler
        WHEN a library calls ``logging.warning``, which configures an empty root logger
        THEN stderr has each later record once and reduced
        """
        marker = _marker()

        with _last_resort_in_use():
            logging.warning("first %s", marker)
            logging.getLogger("some_library").warning("then %s", marker)

        err = capsys.readouterr().err
        assert err.count("then %s [test_foreign_records:") == 1
        assert marker not in err

    def test_a_logger_with_a_handler_is_not_written_twice(self, capsys):
        """
        GIVEN a library that gave its own logger a handler
        WHEN a child of that logger logs a warning
        THEN the last-resort handler leaves the record to it
        """
        parent = logging.getLogger("library_with_handler")
        own = logging.NullHandler()
        parent.addHandler(own)
        try:
            with _last_resort_in_use():
                logging.getLogger("library_with_handler.child").warning("x")
        finally:
            parent.removeHandler(own)

        assert capsys.readouterr().err == ""

    def test_a_logger_cut_off_from_its_parent_is_written(self, capsys):
        """
        GIVEN a logger without a handler that passes nothing on to a parent that has one
        WHEN it logs a warning
        THEN the last-resort handler writes it, because nothing else does
        """
        parent = logging.getLogger("library_with_handler")
        child = logging.getLogger("library_with_handler.cut_off")
        own = logging.NullHandler()
        parent.addHandler(own)
        child.propagate = False
        try:
            with _last_resort_in_use():
                child.warning("left %s", "alone")
        finally:
            parent.removeHandler(own)
            child.propagate = True

        assert "left %s [test_foreign_records:" in capsys.readouterr().err


class TestSentry:
    """Events and breadcrumbs of a library's record carry the reduced record."""

    @staticmethod
    def _sent(kept: Any) -> str:
        sentry_sdk.flush()
        return kept.serialized()

    def test_an_error_record_of_a_library_is_one_event_without_its_values(self, sentry_events):
        """
        GIVEN Sentry started by the app's own initialisation
        WHEN a library logs an ERROR with a value as argument and as extra field
        THEN one event carries the template, and the value is in no envelope
        """
        marker = _marker()

        logging.getLogger("some_library").error("lost %s", marker, extra={"target": marker})

        (event,) = sentry_events().items("event")
        assert event["logentry"]["message"] == "some_library: lost %s"
        assert event["logentry"]["formatted"].startswith("lost %s [test_foreign_records:")
        assert event["logger"] == "some_library"
        assert marker not in self._sent(sentry_events())

    def test_a_warning_of_a_library_is_a_breadcrumb_without_its_values(self, sentry_events):
        """
        GIVEN a library that logged a WARNING with a value
        WHEN the application then logs an ERROR of its own
        THEN the breadcrumb carries the template, and the value is in no envelope
        AND the application's own record is as it was written
        """
        marker = _marker()
        logging.getLogger("some_library").warning("lost %s", marker, extra={"target": marker})

        logging.getLogger("api.test").error("own %s", "text", extra={"event": "own"})

        (event,) = sentry_events().items("event")
        (crumb,) = [
            c for c in event["breadcrumbs"]["values"] if c.get("category") == "some_library"
        ]
        assert crumb["message"].startswith("lost %s [test_foreign_records:")
        assert event["logentry"]["formatted"] == "own text"
        assert event["extra"]["event"] == "own"
        assert marker not in self._sent(sentry_events())

    @pytest.mark.usefixtures("loggers")
    def test_a_task_lost_on_a_loop_with_the_default_handler(self, sentry_events, capsys):
        """
        GIVEN a loop nobody gave the application's handler, as a library's own loop
        WHEN a task on it raises and nobody retrieves the exception
        THEN stderr and the one event name the exception's type, without its text
        """
        marker = _marker()

        async def lose() -> None:
            async def fails() -> None:
                raise RuntimeError(marker)

            task = asyncio.create_task(fails())
            await asyncio.wait([task])

        with _last_resort_in_use():
            asyncio.run(lose())
            gc.collect()

        (event,) = sentry_events().items("event")
        (value,) = event["exception"]["values"]
        assert (value["type"], value["value"]) == ("RuntimeError", "")
        err = capsys.readouterr().err
        assert "RuntimeError" in err
        assert marker not in err
        assert marker not in self._sent(sentry_events())

    @pytest.mark.usefixtures("loggers")
    def test_a_failing_langchain_callback(self, sentry_events, capsys):
        """
        GIVEN a LangChain callback handler that raises, as the tracer can
        WHEN an event is dispatched to it on the async path the assistant uses
        THEN LangChain's warning reaches stderr and the breadcrumbs without the text
        """
        base = pytest.importorskip("langchain_core.callbacks.base")
        manager = pytest.importorskip("langchain_core.callbacks.manager")
        marker = _marker()

        class Failing(base.AsyncCallbackHandler):
            async def on_llm_end(self, *args: Any, **kwargs: Any) -> None:
                raise RuntimeError(marker)

        with _last_resort_in_use():
            asyncio.run(manager.ahandle_event([Failing()], "on_llm_end", None, None))
        logging.getLogger("api.test").error("own")

        err = capsys.readouterr().err
        assert "Error in %s.%s callback: %s [manager:" in err
        assert marker not in err
        sent = self._sent(sentry_events())
        assert "callback: %s [manager:" in sent
        assert marker not in sent
