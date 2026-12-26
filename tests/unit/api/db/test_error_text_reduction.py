"""Tests that a printed traceback names every exception by its type and keeps the frames.

The text of an exception can hold what a user wrote or what a row held, wherever the exception
was raised, so the traceback of any log record is reduced, not only the one of a database error.
Each text is built at run time, so no source line printed in a frame holds it.
"""

import gc
import json
import logging
import sys
import uuid
from collections.abc import Callable
from typing import NoReturn

import pytest

from api.db.error_text import ExcInfo, format_exception_safely, safe_error_text
from api.observability.logging_config import JsonLogFormatter, SafeTextFormatter
from tests.shared.database_errors import SENTINEL as DATABASE_SENTINEL
from tests.shared.database_errors import psycopg3_unique_violation, raised
from tests.shared.emitted_records import emitted_records

_FORMATTERS: dict[str, Callable[[], logging.Formatter]] = {
    "text": lambda: SafeTextFormatter("%(name)s %(levelname)s %(message)s"),
    "json": JsonLogFormatter,
}


class _BadStringError(Exception):
    """An exception whose own text cannot be computed."""

    def __str__(self) -> str:
        raise RuntimeError("no text")


@pytest.fixture
def text() -> str:
    """A text that occurs nowhere in the code."""
    return f"secret-{uuid.uuid4().hex}"


def _exc_info_of(build: Callable[[], BaseException]) -> ExcInfo:
    """Raise what ``build`` returns and return ``sys.exc_info()``."""
    try:
        raise build()
    except BaseException:
        return sys.exc_info()


def _render(formatter: str, exc_info: ExcInfo) -> str:
    """Render a record that holds ``exc_info`` with one of the application's formatters."""
    record = logging.LogRecord("api.x", logging.ERROR, __file__, 1, "failed", None, exc_info)
    output = _FORMATTERS[formatter]().format(record)
    return json.loads(output)["exception"] if formatter == "json" else record.exc_text or ""


def _failing_service(text: str) -> NoReturn:
    raise KeyError(text)


class TestRecordsOfOtherLoggers:
    """A record with ``exc_info`` is reduced whichever logger wrote it."""

    @pytest.mark.parametrize("formatter", sorted(_FORMATTERS))
    @pytest.mark.parametrize(
        ("logger_name", "level", "message"),
        [
            ("api.service.projects", logging.WARNING, "Project lookup failed"),
            ("uvicorn.error", logging.ERROR, "Exception in ASGI application"),
        ],
        ids=["service-warning", "uvicorn-error"],
    )
    def test_the_traceback_names_the_types_and_frames_and_no_text(
        self, text: str, formatter: str, logger_name: str, level: int, message: str
    ):
        """
        GIVEN a record of an application logger and one of uvicorn's, each with an exception
            raised from a service function, with a cause, whose messages hold a text
        WHEN the record is rendered, as it is emitted, by the text and the JSON formatter
        THEN the output names the types and the frames and does not hold the text
        """
        try:
            try:
                _failing_service(text)
            except KeyError as cause:
                raise ValueError(f"lookup failed for {text}") from cause
        except ValueError:
            with emitted_records([logger_name], [_FORMATTERS[formatter]()]) as read:
                logging.getLogger(logger_name).log(level, message, exc_info=True)

        (emitted,) = read()
        assert text not in emitted.text
        for expected in ("KeyError", "ValueError", "_failing_service"):
            assert expected in emitted.text


class TestWhereAMessageCanHide:
    """No place that holds text of an exception reaches the output, and nothing raises."""

    @staticmethod
    def _notes(text: str) -> BaseException:
        error = ValueError("plain")
        error.add_note(f"note {text}")
        return error

    @staticmethod
    def _groups(text: str) -> BaseException:
        inner = ExceptionGroup(f"inner {text}", [KeyError(text), TypeError(f"type {text}")])
        return ExceptionGroup(f"outer {text}", [ValueError(f"member {text}"), inner])

    @staticmethod
    def _key(text: str) -> BaseException:
        return KeyError(text)

    @staticmethod
    def _syntax(text: str) -> BaseException:
        return SyntaxError(f"bad {text}", ("module.py", 1, 5, f"value = '{text}'\n", 1, 8))

    @staticmethod
    def _str_raises(text: str) -> BaseException:
        return _BadStringError(text)

    @staticmethod
    def _past_the_recursion_limit(text: str) -> BaseException:
        # Free what earlier tests on this worker left for the collector now, at a shallow stack:
        # near the recursion limit a finalizer reports through the unraisable hook, which pytest
        # can no longer format there, so a test that renders this chain failed or passed with
        # the test distribution.
        gc.collect()
        error: BaseException = KeyError(text)
        for _ in range(sys.getrecursionlimit() + 100):
            outer = ValueError(text)
            outer.__cause__ = error
            error = outer
        return error

    @staticmethod
    def _cycle(text: str) -> BaseException:
        first = ValueError(f"first {text}")
        second = KeyError(f"second {text}")
        first.__cause__ = second
        second.__context__ = first
        return first

    @pytest.mark.parametrize("formatter", sorted(_FORMATTERS))
    @pytest.mark.parametrize(
        ("build", "types"),
        [
            ("_notes", ["ValueError"]),
            ("_groups", ["ExceptionGroup", "ValueError", "KeyError", "TypeError"]),
            ("_key", ["KeyError"]),
            ("_syntax", ["SyntaxError"]),
            ("_str_raises", ["_BadStringError"]),
            ("_past_the_recursion_limit", ["ValueError"]),
            ("_cycle", ["ValueError", "KeyError"]),
        ],
    )
    def test_the_output_names_the_types_and_holds_no_text(
        self, text: str, formatter: str, build: str, types: list[str]
    ):
        """
        GIVEN an exception with the text in a place a message can hide in
        WHEN a record that holds it is rendered
        THEN the formatter does not raise, the output names the types and has no text
        """
        exc_info = _exc_info_of(lambda: getattr(self, build)(text))

        printed = _render(formatter, exc_info)

        assert text not in printed
        for expected in types:
            assert expected in printed

    def test_a_group_wider_than_the_limit_is_cut_with_a_count(self, text: str):
        """
        GIVEN an exception group with forty members
        WHEN its traceback is formatted
        THEN fifteen members are printed, one line says how many were left out, and no text
        """
        exc_info = _exc_info_of(
            lambda: ExceptionGroup("wide", [ValueError(f"{text}{i}") for i in range(40)])
        )

        printed = format_exception_safely(exc_info)

        assert printed is not None
        assert text not in printed
        assert "Sub-exception 15 of 40:" in printed
        assert "Sub-exception 16 of 40:" not in printed
        assert "25 more sub-exceptions not shown" in printed

    def test_groups_nested_deeper_than_the_limit_are_cut_with_a_count(self, text: str):
        """
        GIVEN twelve exception groups nested in each other around one error
        WHEN the traceback is formatted
        THEN at most ten levels are printed and one line says what was left out
        """
        group: BaseException = ValueError(text)
        for level in range(12):
            group = ExceptionGroup(f"level {level} {text}", [group])

        printed = format_exception_safely(_exc_info_of(lambda: group))

        assert printed is not None
        assert text not in printed
        assert printed.count("ExceptionGroup\n") == 10
        assert "1 more sub-exception not shown" in printed

    def test_a_chain_that_cannot_be_printed_names_only_the_top_type(self, text: str):
        """
        GIVEN a chain past the recursion limit
        WHEN it is formatted
        THEN the result names the type of the top exception, says the traceback could not be
            printed, and holds no text
        """
        exc_info = _exc_info_of(lambda: self._past_the_recursion_limit(text))

        printed = format_exception_safely(exc_info)

        assert printed == "ValueError\n(the traceback of this error could not be printed)"


class TestAMixedChain:
    """A database error keeps its reduced text under an exception of the application."""

    @pytest.mark.parametrize("formatter", sorted(_FORMATTERS))
    def test_the_database_lines_are_reduced_and_the_other_is_the_type(
        self, text: str, formatter: str
    ):
        """
        GIVEN a runtime error holding a text, raised from a statement error that was raised
            from a driver error
        WHEN the chain is formatted
        THEN each database line is its type and the reduced text with the SQLSTATE
        AND the runtime error's line is its type alone
        AND neither the text nor the row value is printed
        """
        wrapped, orig = psycopg3_unique_violation()
        try:
            try:
                raised(wrapped, orig)
                raise wrapped from orig
            except Exception as caught:
                raise RuntimeError(f"signup failed for {text}") from caught
        except RuntimeError:
            exc_info = sys.exc_info()

        printed = _render(formatter, exc_info)

        lines = printed.splitlines()
        assert lines[-1] == "RuntimeError"
        assert f"sqlalchemy.exc.IntegrityError: {safe_error_text(wrapped)}" in lines
        assert f"psycopg.errors.UniqueViolation: {safe_error_text(orig)}" in lines
        assert "SQLSTATE 23505" in printed
        assert text not in printed
        assert DATABASE_SENTINEL not in printed


class TestACachedTraceback:
    """A traceback an earlier handler cached on the record is never written."""

    @pytest.mark.parametrize("formatter", sorted(_FORMATTERS))
    def test_a_raw_cached_traceback_is_replaced_by_the_reduced_one(self, text: str, formatter: str):
        """
        GIVEN a record whose ``exc_text`` an earlier handler set to the standard library's
            traceback, with a text in it
        WHEN the text or the JSON formatter writes the record
        THEN the output does not hold the text, and ``exc_text`` holds the reduced traceback for
            the handlers that follow
        """
        exc_info = _exc_info_of(lambda: KeyError(text))
        record = logging.LogRecord("api.x", logging.ERROR, __file__, 1, "failed", None, exc_info)
        record.exc_text = logging.Formatter().formatException(exc_info)
        assert text in record.exc_text

        written = _FORMATTERS[formatter]().format(record)

        assert text not in written
        assert text not in (record.exc_text or "")
        assert (record.exc_text or "").splitlines()[-1] == "KeyError"
