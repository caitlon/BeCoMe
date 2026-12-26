"""Tests that no failure outside a ``try`` carries the text of its exception to a log or stderr.

The event loop's default handler, ``threading.excepthook`` and ``sys.unraisablehook`` print the
message of an exception themselves, past the log formatters and Sentry's ``before_send``.
``api.observability.error_hooks`` replaces them, the loop's handler while the app runs and the other
two for the life of the process. Each test builds its marker text at run time, installs the hooks it
needs, restores every one it touched, and reads the output of the real formatters, of Sentry's
envelopes and of stderr.
"""

import asyncio
import atexit
import gc
import logging
import sys
import threading
import traceback
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

import anyio
import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from pydantic import ValidationError, create_model
from sentry_sdk.integrations.unraisablehook import _make_unraisable

from api.observability.error_hooks import (
    LifespanFailedError,
    exit_unraisable_hook,
    install_loop_handler,
    install_process_hooks,
    loop_exception_handler,
    process_excepthook,
    thread_excepthook,
    unraisable_hook,
)
from api.observability.logging_config import JsonLogFormatter, SafeTextFormatter
from tests.shared.sentry_capture import KeepEnvelopes

_TEXT_FORMAT = "%(asctime)s %(levelname)-8s [%(name)s] %(message)s"


class _Capture(logging.Handler):
    """A handler that keeps each record and the lines both production formatters make of it."""

    def __init__(self) -> None:
        super().__init__(logging.NOTSET)
        self.records: list[logging.LogRecord] = []
        self.lines: list[str] = []
        self._formatters = (JsonLogFormatter(), SafeTextFormatter(_TEXT_FORMAT))

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)
        self.lines.extend(formatter.format(record) for formatter in self._formatters)

    def events(self, event: str) -> list[logging.LogRecord]:
        """Return the records logged with ``extra={"event": event}``."""
        return [record for record in self.records if getattr(record, "event", None) == event]

    def assert_text_absent(self, text: str) -> None:
        """Fail when ``text`` is in a message, an extra field or a formatted line."""
        assert self.records, "no record was logged, so the check below proves nothing"
        for record in self.records:
            # The exception object itself holds its message. ``threadName`` is the name of the
            # thread that logs, a standard attribute that neither formatter writes.
            fields = {
                key: value
                for key, value in vars(record).items()
                if key not in {"exc_info", "threadName"}
            }
            assert text not in record.getMessage()
            assert text not in repr(fields)
        for line in self.lines:
            assert text not in line


@pytest.fixture
def capture() -> Iterator[_Capture]:
    """Attach the capturing handler to ``api.runtime`` alone, whatever logging state is global."""
    gc.collect()  # garbage of earlier tests must not reach this capture
    logger = logging.getLogger("api.runtime")
    handler = _Capture()
    saved = (logger.handlers[:], logger.level, logger.propagate, logger.disabled)
    logger.handlers = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.disabled = False
    try:
        yield handler
    finally:
        logger.handlers, logger.level, logger.propagate, logger.disabled = saved


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    """A fresh event loop that is not running, closed afterwards."""
    new_loop = asyncio.new_event_loop()
    try:
        yield new_loop
    finally:
        new_loop.close()


@pytest.fixture
def hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Put the thread and unraisable hooks in place for one test."""
    monkeypatch.setattr(threading, "excepthook", thread_excepthook)
    monkeypatch.setattr(sys, "unraisablehook", unraisable_hook)


def _sentinel() -> str:
    return f"sentinel-{uuid.uuid4().hex}"


def _envelope_bytes(kept: KeepEnvelopes) -> bytes:
    """Return every envelope as the bytes the transport would send."""
    sentry_sdk.flush()
    return b"".join(envelope.serialize() for envelope in kept.envelopes)


def _lose_a_task(loop: asyncio.AbstractEventLoop, text: str) -> None:
    """Run a task that raises, and drop it without anyone retrieving its exception."""

    async def fails() -> None:
        raise RuntimeError(text)

    task = loop.create_task(fails())
    loop.run_until_complete(asyncio.wait([task]))
    del task
    gc.collect()


def _failing_finaliser(text: str, shown: str) -> object:
    """Build an object whose finaliser raises, which the interpreter reports as unraisable.

    ``shown`` stands in for everything the default hook prints besides the exception: it is the
    object's ``repr()`` and ``str()`` and the finaliser's qualified name, which the interpreter
    puts into the message of the report.
    """

    class Failing:
        def __del__(self) -> None:
            raise RuntimeError(text)

        def __repr__(self) -> str:
            return shown

        __str__ = __repr__

    Failing.__del__.__qualname__ = shown
    return Failing()


class _Shown:
    """An object whose ``repr()`` and ``str()`` are a marker the hooks must never log."""

    def __init__(self, text: str) -> None:
        self._text = text

    def __repr__(self) -> str:
        return self._text

    __str__ = __repr__


class TestEventLoopHandler:
    """The handler logs the type of an unretrieved exception and nothing from the context."""

    def test_an_unretrieved_task_exception_is_logged_without_its_message(
        self, capture, loop, capsys
    ):
        """
        GIVEN a loop with the handler set
        WHEN a task raises an exception that nobody retrieves and the task is collected
        THEN an ERROR record names the exception type and the context keys
        AND the exception's message is in no message, no field, no formatted line and not on
            stderr
        """
        text = _sentinel()
        loop.set_exception_handler(loop_exception_handler)

        _lose_a_task(loop, text)

        (record,) = capture.events("event_loop_exception")
        assert record.levelno == logging.ERROR
        assert record.exception_type == "RuntimeError"
        assert "exception" in record.context_keys
        assert any("RuntimeError" in line for line in capture.lines)
        capture.assert_text_absent(text)
        assert text not in capsys.readouterr().err

    def test_the_default_handler_would_log_the_message(self, loop):
        """
        GIVEN a loop with no handler set
        WHEN the same task is lost
        THEN the ``asyncio`` logger's message holds the exception's message, which is why
             the handler above is installed
        """
        from tests.shared.helpers import captured_log_records

        text = _sentinel()

        with captured_log_records("asyncio") as records:
            _lose_a_task(loop, text)

        assert any(text in record.getMessage() for record in records)

    def test_a_context_without_an_exception_logs_its_key_names_only(self, capture, loop):
        """
        GIVEN a context that has a message and a task but no exception
        WHEN the handler is called
        THEN a WARNING record lists the sorted keys, and the message text is nowhere
        """
        text = _sentinel()

        loop_exception_handler(loop, {"message": text, "task": object()})

        (record,) = capture.events("event_loop_error")
        assert record.levelno == logging.WARNING
        assert record.context_keys == ["message", "task"]
        capture.assert_text_absent(text)


class TestThreadHook:
    """The handler logs a thread's exception without the thread or the message."""

    def test_an_exception_in_a_thread_stays_out_of_logs_stderr_and_sentry(
        self, sentry_events, hooks, capture, capsys
    ):
        """
        GIVEN Sentry started by the app's own initialisation and the hooks installed
        WHEN a thread raises an exception whose message holds a marker
        THEN our record carries the exception type
        AND Sentry received one event for it, with the exception type and an empty value
        AND the marker is in no record, no formatted line, no envelope and not on stderr
        """
        text = _sentinel()

        def fails() -> None:
            raise ValueError(text)

        thread = threading.Thread(target=fails, name=f"worker-{text}")
        thread.start()
        thread.join()

        (record,) = capture.events("thread_exception")
        assert record.exception_type == "ValueError"
        capture.assert_text_absent(text)
        sent = _envelope_bytes(sentry_events())
        (event,) = sentry_events().items("event")
        (value,) = event["exception"]["values"]
        assert (value["type"], value["value"]) == ("ValueError", "")
        assert text.encode() not in sent
        assert f"worker-{text}".encode() not in sent
        assert text not in capsys.readouterr().err

    def test_system_exit_is_ignored_like_the_default_hook(self, hooks, capture):
        """
        GIVEN the hooks installed
        WHEN a thread ends with ``SystemExit``
        THEN nothing is logged
        """
        thread = threading.Thread(target=sys.exit)
        thread.start()
        thread.join()

        assert capture.records == []


class TestUnraisableHook:
    """The handler logs an unraisable exception without the object or the message."""

    def test_a_failing_finaliser_stays_out_of_logs_and_stderr(self, hooks, capture, capsys):
        """
        GIVEN the hooks installed
        WHEN the finaliser of an object raises an exception whose message holds a marker, on
             an object whose repr and finaliser name hold another marker
        THEN an ERROR record names the exception type
        AND neither marker is in any record, any formatted line or on stderr
        """
        text, shown = _sentinel(), _sentinel()

        victim = _failing_finaliser(text, shown)
        del victim
        gc.collect()

        (record,) = [
            found
            for found in capture.events("unraisable_exception")
            if found.exception_type == "RuntimeError"
        ]
        assert record.levelno == logging.ERROR
        err = capsys.readouterr().err
        for marker in (text, shown):
            capture.assert_text_absent(marker)
            assert marker not in err

    def test_an_unraisable_without_an_exception_value_is_logged_without_a_trace(self, capture):
        """
        GIVEN an unraisable whose exception value is missing
        WHEN the hook is called
        THEN an ERROR record is written with the type and no traceback
        AND neither the note nor the repr and str of the object is in any record or line
        """
        shown = _sentinel()
        unraisable = SimpleNamespace(
            exc_type=RuntimeError,
            exc_value=None,
            exc_traceback=None,
            err_msg=_sentinel(),
            object=_Shown(shown),
        )

        unraisable_hook(unraisable)

        (record,) = capture.events("unraisable_exception")
        assert record.exc_info is None
        assert record.exception_type == "RuntimeError"
        capture.assert_text_absent(unraisable.err_msg)
        capture.assert_text_absent(shown)


class TestProcessHook:
    """The hook logs what ends the process, and prints only what holds no foreign text."""

    @staticmethod
    def _call(exc: BaseException) -> None:
        process_excepthook(type(exc), exc, exc.__traceback__)

    def test_the_exception_is_logged_without_its_message(self, capture, capsys):
        """
        GIVEN a raised exception whose message holds a marker
        WHEN the process hook gets it
        THEN an ERROR record names the type and keeps the traceback
        AND the marker is in no record, no formatted line and not on stderr
        """
        text = _sentinel()
        try:
            raise ValueError(text)
        except ValueError as caught:
            self._call(caught)

        (record,) = capture.events("process_exception")
        assert record.levelno == logging.ERROR
        assert record.exception_type == "ValueError"
        assert any("Traceback" in line for line in capture.lines)
        capture.assert_text_absent(text)
        assert text not in capsys.readouterr().err

    def test_an_interrupt_is_printed_without_the_text_behind_it(self, capture, capsys):
        """
        GIVEN an interrupt that arrived while an exception with a marker was handled
        WHEN the process hook gets it
        THEN its traceback is on stderr, without the marker, and nothing is logged
        """
        text = _sentinel()
        try:
            try:
                raise ValueError(text)
            except ValueError:
                raise KeyboardInterrupt  # noqa: B904 - the context is what the test needs
        except KeyboardInterrupt as caught:
            self._call(caught)

        err = capsys.readouterr().err
        assert err.endswith("\nKeyboardInterrupt\n")
        assert "ValueError" in err
        assert text not in err
        assert capture.records == []

    def test_a_validation_error_of_another_model_is_logged_not_printed(self, capture, capsys):
        """
        GIVEN a validation error of a model that is not the settings
        WHEN the process hook gets it
        THEN it is logged like any exception, and the rejected value is nowhere
        """
        text = _sentinel()
        with pytest.raises(ValidationError) as caught:
            create_model("Payload", count=(int, ...))(count=text)

        self._call(caught.value)

        (record,) = capture.events("process_exception")
        assert record.exception_type == "ValidationError"
        capture.assert_text_absent(text)
        assert text not in capsys.readouterr().err

    def test_installing_puts_all_three_in_place_with_a_safe_last_resort_handler(self, monkeypatch):
        """
        GIVEN the interpreter's own hooks and a last-resort handler with no formatter
        WHEN the process hooks are installed
        THEN ours are in place and that handler reduces exceptions
        AND the function that puts the exit hook in place is registered to run at exit
        """
        last_resort = logging.StreamHandler()
        registered: list[Any] = []
        monkeypatch.setattr(logging, "lastResort", last_resort)
        monkeypatch.setattr(sys, "excepthook", sys.__excepthook__)
        monkeypatch.setattr(threading, "excepthook", threading.__excepthook__)
        monkeypatch.setattr(sys, "unraisablehook", sys.__unraisablehook__)
        monkeypatch.setattr(logging.getLogger(), "handlers", [])
        monkeypatch.setattr(atexit, "register", registered.append)

        install_process_hooks()

        assert sys.excepthook is process_excepthook
        assert threading.excepthook is thread_excepthook
        assert sys.unraisablehook is unraisable_hook
        assert isinstance(last_resort.formatter, SafeTextFormatter)
        (at_exit,) = registered
        at_exit()
        assert sys.unraisablehook is exit_unraisable_hook


class TestExitHook:
    """The hook of the interpreter's exit prints a type and a place, and reads nothing else."""

    @pytest.mark.parametrize("raised", [True, False])
    def test_it_prints_one_line_without_the_text_or_the_object(self, capsys, raised):
        """
        GIVEN an unraisable exception with a marker, with and without a traceback
        WHEN the exit hook gets it
        THEN stderr has one line with the type, and the line that raised when there is one
        """
        text = _sentinel()
        exc = ValueError(text)

        def fail() -> None:
            raise exc

        if raised:
            with pytest.raises(ValueError, match=text):
                fail()

        exit_unraisable_hook(
            SimpleNamespace(
                exc_type=ValueError,
                exc_value=exc,
                exc_traceback=exc.__traceback__,
                err_msg=text,
                object=_Shown(text),
            )
        )

        line = "Unraisable exception at interpreter exit: ValueError"
        err = capsys.readouterr().err
        if raised:
            assert err == f"{line} at {__file__}:{fail.__code__.co_firstlineno + 1}\n"
        else:
            assert err == f"{line}\n"
        assert text not in err


def _only_exception_value(kept: KeepEnvelopes) -> dict[str, Any]:
    """Return the one exception value of the one event the transport received."""
    (event,) = kept.items("event")
    (value,) = event["exception"]["values"]
    return dict(value)


class _FalsyError(RuntimeError):
    """An exception whose truth value is false, as a container-like error class can be."""

    def __len__(self) -> int:
        return 0


class TestFalsyException:
    """A falsy exception keeps its traceback, because exc_info is passed as a tuple."""

    def test_every_hook_keeps_exc_info_for_a_falsy_exception(self, capture, loop):
        """
        GIVEN a raised exception whose class has ``__len__`` returning 0, so it is falsy
        WHEN the loop handler, the thread hook and the unraisable hook each log it
        THEN each record keeps ``exc_info`` with the exception and its traceback
        AND a formatted line shows the exception type
        """
        text = _sentinel()
        try:
            raise _FalsyError(text)
        except _FalsyError as caught:
            exc = caught
        assert not exc

        loop_exception_handler(loop, {"exception": exc})
        thread_excepthook(
            cast(
                "threading.ExceptHookArgs",
                SimpleNamespace(
                    exc_type=_FalsyError,
                    exc_value=exc,
                    exc_traceback=exc.__traceback__,
                    thread=None,
                ),
            )
        )
        unraisable_hook(
            SimpleNamespace(
                exc_type=_FalsyError,
                exc_value=exc,
                exc_traceback=exc.__traceback__,
                err_msg=None,
                object=None,
            )
        )

        assert len(capture.records) == 3
        for record in capture.records:
            assert record.exc_info == (_FalsyError, exc, exc.__traceback__)
        assert sum("_FalsyError" in line for line in capture.lines) == 6
        capture.assert_text_absent(text)


class TestSentryEnvelopes:
    """Whatever path logs the failure, the marker does not reach an envelope."""

    def test_an_unretrieved_task_exception_stays_out_of_envelopes(
        self, sentry_events, capture, loop
    ):
        """
        GIVEN Sentry started by the app's own initialisation and a loop with the handler set
        WHEN a task raises an exception that nobody retrieves and the task is collected
        THEN Sentry received an event whose exception has the type and an empty value
        AND the marker is in no envelope
        """
        text = _sentinel()
        loop.set_exception_handler(loop_exception_handler)

        _lose_a_task(loop, text)

        sent = _envelope_bytes(sentry_events())
        (event,) = sentry_events().items("event")
        (value,) = event["exception"]["values"]
        assert (value["type"], value["value"]) == ("RuntimeError", "")
        assert text.encode() not in sent
        capture.assert_text_absent(text)

    def test_an_unraisable_exception_reaches_sentry_once_without_its_text(
        self, sentry_events, monkeypatch, capture, capsys
    ):
        """
        GIVEN Sentry started by the app's own initialisation, and its hook around ours, as the
              SDK sets it up in a fresh process
        WHEN a finaliser raises an exception whose message holds a marker, on an object whose
             repr holds another
        THEN our record is written and Sentry received one event, the one of its own hook, with
             the type and an empty value
        AND neither marker is in any envelope, any record or on stderr
        """
        text, shown = _sentinel(), _sentinel()
        monkeypatch.setattr(sys, "unraisablehook", _make_unraisable(unraisable_hook))

        victim = _failing_finaliser(text, shown)
        del victim
        gc.collect()

        sent = _envelope_bytes(sentry_events())
        value = _only_exception_value(sentry_events())
        assert (value["type"], value["value"]) == ("RuntimeError", "")
        assert value["mechanism"]["type"] == "unraisablehook"
        assert capture.events("unraisable_exception")
        err = capsys.readouterr().err
        for marker in (text, shown):
            assert marker.encode() not in sent
            capture.assert_text_absent(marker)
            assert marker not in err


class TestInstall:
    """The loop's handler is swapped and the previous one comes back."""

    def test_the_previous_handler_comes_back_exactly(self, loop):
        """
        GIVEN a custom handler on the loop
        WHEN ours is installed and then restored
        THEN ours stood in its place in between, and the custom one is back
        """

        def loop_handler(_loop: Any, _context: Any) -> None: ...

        loop.set_exception_handler(loop_handler)

        restore = install_loop_handler(loop)
        assert loop.get_exception_handler() is loop_exception_handler
        restore()

        assert loop.get_exception_handler() is loop_handler

    def test_a_loop_without_a_handler_gets_none_back(self, loop):
        """
        GIVEN a loop that has no exception handler
        WHEN ours is installed and then restored
        THEN the loop has no handler again, so its default handler runs
        """
        assert loop.get_exception_handler() is None

        install_loop_handler(loop)()

        assert loop.get_exception_handler() is None


@pytest.fixture
def app_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Iterator[None]:
    """Settings for a dev app outside the repository's .env, with the settings cache cleared."""
    from api.config import get_settings

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
    monkeypatch.setenv("ASSISTANT_ENABLED", "false")
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


@contextmanager
def _backends_stubbed() -> Iterator[None]:
    with (
        patch("api.main.create_db_and_tables"),
        patch("api.main.warm_up_connection_pool"),
    ):
        yield


def _hooks_now() -> tuple[Any, Any]:
    return (threading.excepthook, sys.unraisablehook)


@pytest.fixture(scope="module")
def _hooks_left_behind() -> None:
    """Leave the hooks in place before a test starts, as an import of ``api.main`` does."""
    threading.excepthook = thread_excepthook
    sys.unraisablehook = unraisable_hook


@pytest.mark.usefixtures("_hooks_left_behind")
def test_a_test_runs_with_the_hooks_of_pytest():
    """
    GIVEN our hooks in place since before the test
    WHEN the test runs
    THEN the hooks are pytest's own, so it warns about a thread or a finaliser that fails
    """
    assert [hook.func.__module__ for hook in _hooks_now()] == [
        "_pytest.threadexception",
        "_pytest.unraisableexception",
    ]


@pytest.mark.usefixtures("app_env")
class TestLifespan:
    """The app's lifespan sets the loop's handler and leaves the hooks of the process alone."""

    def test_the_hooks_of_the_process_are_the_same_before_inside_and_after(self):
        """
        GIVEN the app built with ``create_app``
        WHEN it runs under its lifespan in a test client and stops
        THEN the thread and unraisable hooks are the ones that were there before
        """
        from api.main import create_app

        before = _hooks_now()
        with _backends_stubbed(), TestClient(create_app()):
            assert _hooks_now() == before
        assert _hooks_now() == before

    def test_the_running_loop_gets_the_handler_and_loses_it_at_shutdown(self):
        """
        GIVEN the lifespan entered in a running event loop
        WHEN the loop's exception handler is read inside and after the lifespan
        THEN it is ours inside and the loop's previous one, none, after
        """
        from api.main import create_app, lifespan

        async def run() -> tuple[Any, Any]:
            running = asyncio.get_running_loop()
            async with lifespan(create_app()):
                inside = running.get_exception_handler()
            return inside, running.get_exception_handler()

        with _backends_stubbed():
            inside, after = asyncio.run(run())

        assert inside is loop_exception_handler
        assert after is None

    def test_the_loop_handler_is_restored_when_the_shutdown_cleanup_raises(self):
        """
        GIVEN a lifespan whose last shutdown step raises
        WHEN the app stops
        THEN the caller learns that the stop failed and the loop has its previous handler
        """
        from api.main import create_app, lifespan

        def fail_on_shutdown(message: str, *args: Any, **kwargs: Any) -> None:
            if kwargs.get("extra", {}).get("event") == "app_shutdown":
                raise OSError("log sink closed")

        async def run() -> Any:
            with pytest.raises(LifespanFailedError):
                async with lifespan(create_app()):
                    pass
            return asyncio.get_running_loop().get_exception_handler()

        with (
            _backends_stubbed(),
            patch("api.main.logger.info", side_effect=fail_on_shutdown),
        ):
            assert asyncio.run(run()) is None

    @pytest.mark.parametrize("step", ["startup", "shutdown"])
    def test_a_cancellation_of_the_start_or_the_stop_is_logged_as_its_failure(self, step, capture):
        """
        GIVEN a start or a stop that is cancelled, which no exception outside the lifespan explains
        WHEN the lifespan runs
        THEN the failure is logged with its type and the stand-in reaches the caller
        """
        from api.main import create_app, lifespan

        def cancel(*args: Any, **kwargs: Any) -> None:
            if step == "startup" or kwargs["extra"]["event"] == "app_shutdown":
                raise asyncio.CancelledError

        target = "create_db_and_tables" if step == "startup" else "logger.info"

        async def run() -> None:
            async with lifespan(create_app()):
                pass

        with (
            _backends_stubbed(),
            patch(f"api.main.{target}", side_effect=cancel),
            pytest.raises(LifespanFailedError),
        ):
            asyncio.run(run())

        (record,) = capture.events(f"app_{step}_failed")
        assert record.exception_type == "CancelledError"

    def test_a_lifespan_closed_while_it_serves_reports_nothing(self, capture):
        """
        GIVEN a running lifespan
        WHEN its generator is closed, as the interpreter does with one that is never finished
        THEN it closes without an error and no failure is logged
        """
        from api.main import create_app, lifespan

        async def run() -> None:
            running = lifespan(create_app())
            await running.__aenter__()
            await running.gen.aclose()

        with _backends_stubbed():
            asyncio.run(run())

        assert capture.records == []

    @pytest.mark.parametrize(
        ("error", "step"),
        [
            (asyncio.CancelledError, "serving"),
            *((e, s) for e in (KeyboardInterrupt, SystemExit) for s in ("startup", "serving")),
            (KeyboardInterrupt, "shutdown"),
            (SystemExit, "shutdown"),
        ],
    )
    def test_a_cancellation_or_an_interrupt_passes_without_what_is_behind_it(
        self, error, step, capture
    ):
        """
        GIVEN a lifespan that starts, serves or stops
        WHEN an interrupt, or a cancellation while it serves, is raised over another exception
        THEN the same object leaves the lifespan and its printed form holds no marker
        AND no failure is logged
        """
        from api.main import create_app, lifespan

        text = _sentinel()
        # The text of a cancellation is asyncio's and stays, the text of an interrupt goes.
        ending = error() if error is asyncio.CancelledError else error(text)

        def end(*args: Any, **kwargs: Any) -> None:
            if step == "shutdown" and kwargs["extra"]["event"] != "app_shutdown":
                return
            try:
                raise ValueError(text)
            except ValueError:
                raise ending  # noqa: B904 - the context is what the test needs

        async def run() -> None:
            async with lifespan(create_app()):
                if step == "serving":
                    end()

        target = {"startup": "create_db_and_tables", "shutdown": "logger.info"}.get(step)
        planted = patch(f"api.main.{target}", side_effect=end) if target else nullcontext()
        with (
            _backends_stubbed(),
            planted,
            pytest.raises(error) as caught,
            asyncio.Runner() as runner,
        ):
            runner.run(run())

        assert caught.value is ending
        assert text not in "".join(traceback.format_exception(ending))
        assert capture.records == []

    def test_a_cancellation_keeps_the_text_its_cancel_scope_looks_for(self):
        """
        GIVEN a lifespan inside a cancel scope that times out while the app serves
        WHEN the scope cancels it
        THEN the scope recognises its own cancellation and absorbs it
        """
        from api.main import create_app, lifespan

        async def run() -> bool:
            with anyio.move_on_after(0.01) as scope:
                async with lifespan(create_app()):
                    await asyncio.sleep(5)
            return scope.cancelled_caught

        with _backends_stubbed():
            assert asyncio.run(run())
