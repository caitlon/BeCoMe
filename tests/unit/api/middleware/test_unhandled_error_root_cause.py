"""Tests that the record of an unhandled exception names the first exception of its chain.

``root_cause_type`` is the type of the exception the printed traceback shows first, found the
way the traceback is printed: the cause, else the context unless it is suppressed.
"""

import logging
from collections.abc import Callable

import pytest
from starlette.requests import Request

from api.db.error_text import format_exception_safely
from api.middleware.exception_handlers import unhandled_exception_handler
from tests.shared.helpers import captured_log_records


class _FirstError(Exception):
    """The exception raised first."""


class _SecondError(Exception):
    """The exception raised from or while handling the first."""


class _ThirdError(Exception):
    """The exception raised from or while handling the second."""


def _request() -> Request:
    """Build a request for the handler to log about."""
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/boom",
            "raw_path": b"/boom",
            "query_string": b"",
            "headers": [],
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 1234),
        }
    )


def _no_chain() -> BaseException:
    try:
        raise _SecondError("alone")
    except _SecondError as error:
        return error


def _from_cause() -> BaseException:
    try:
        try:
            raise _FirstError("first")
        except _FirstError as first:
            raise _SecondError("second") from first
    except _SecondError as error:
        return error


def _implicit_context() -> BaseException:
    try:
        try:
            raise _FirstError("first")
        except _FirstError:
            raise _SecondError("second")  # noqa: B904 - the context is implicit
    except _SecondError as error:
        return error


def _from_none() -> BaseException:
    try:
        try:
            raise _FirstError("first")
        except _FirstError:
            raise _SecondError("second") from None
    except _SecondError as error:
        return error


def _three_deep() -> BaseException:
    try:
        try:
            try:
                raise _FirstError("first")
            except _FirstError:
                raise _SecondError("second")  # noqa: B904 - the context is implicit
        except _SecondError as second:
            raise _ThirdError("third") from second
    except _ThirdError as error:
        return error


def _three_deep_cut_in_the_middle() -> BaseException:
    try:
        try:
            try:
                raise _FirstError("first")
            except _FirstError:
                raise _SecondError("second") from None
        except _SecondError as second:
            raise _ThirdError("third") from second
    except _ThirdError as error:
        return error


def _cycle() -> BaseException:
    first = _FirstError("first")
    second = _SecondError("second")
    first.__cause__ = second
    second.__context__ = first
    try:
        raise first
    except _FirstError as error:
        return error


# The exception the traceback prints first, by the name of its type.
_CASES: list[tuple[Callable[[], BaseException], str, str]] = [
    (_no_chain, "_SecondError", "_SecondError"),
    (_from_cause, "_SecondError", "_FirstError"),
    (_implicit_context, "_SecondError", "_FirstError"),
    (_from_none, "_SecondError", "_SecondError"),
    (_three_deep, "_ThirdError", "_FirstError"),
    (_three_deep_cut_in_the_middle, "_ThirdError", "_SecondError"),
    (_cycle, "_FirstError", "_SecondError"),
]
_IDS = [build.__name__.strip("_").replace("_", "-") for build, _, _ in _CASES]


def _record_of(error: BaseException) -> logging.LogRecord:
    """Return the record the handler writes for ``error``."""
    with captured_log_records("api.exception") as records:
        unhandled_exception_handler(_request(), error)  # type: ignore[arg-type]
    (record,) = records
    return record


@pytest.mark.parametrize(("build", "raised", "first"), _CASES, ids=_IDS)
def test_the_record_names_the_type_raised_and_the_first_of_the_chain(
    build: Callable[[], BaseException], raised: str, first: str
):
    """
    GIVEN an unhandled exception with no chain, a cause, an implicit context, a suppressed
        context, a chain of three or a cycle
    WHEN the handler logs it
    THEN ``exception_type`` is the type of the exception itself and ``root_cause_type`` the
        type of the first exception the chain leads to, ending where a cycle closes
    """
    # GIVEN
    error = build()

    # WHEN
    record = _record_of(error)

    # THEN
    assert record.exception_type == raised  # type: ignore[attr-defined]
    assert record.root_cause_type == first  # type: ignore[attr-defined]


@pytest.mark.parametrize("build", [case[0] for case in _CASES], ids=_IDS)
def test_the_field_is_the_exception_the_printed_traceback_shows_first(
    build: Callable[[], BaseException],
):
    """
    GIVEN the same exceptions
    WHEN the record's traceback is printed by the application's formatter
    THEN the first closing line of the printed text names the type the record gives as its
        ``root_cause_type``
    """
    # GIVEN
    error = build()

    # WHEN
    printed = format_exception_safely((type(error), error, error.__traceback__))
    record = _record_of(error)

    # THEN
    assert printed is not None
    closing = next(
        line
        for line in printed.splitlines()
        if line and not line.startswith((" ", "Traceback", "The above", "During"))
    )

    assert closing.rsplit(".", maxsplit=1)[-1] == record.root_cause_type  # type: ignore[attr-defined]
