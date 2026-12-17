"""Tests that the record of an unhandled exception names the first exception of its chain.

``root_cause_type`` is the type of the exception the printed traceback shows first, found the
way the traceback is printed: the cause, else the context unless it is suppressed.
"""

import logging
from collections.abc import Callable

import pytest
from starlette.requests import Request

from api.db.error_text import first_exception, format_exception_safely
from api.middleware.exception_handlers import unhandled_exception_handler
from tests.shared.helpers import captured_log_records


class _FirstError(Exception):
    """The exception raised first."""


class _SecondError(Exception):
    """The exception raised from or while handling the first."""


class _ThirdError(Exception):
    """The exception raised from or while handling the second."""


class _UnreadableChainError(Exception):
    """An exception whose cause cannot be read."""

    @property
    def __cause__(self) -> BaseException | None:  # type: ignore[override]
        raise RuntimeError("the cause cannot be read")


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


def _cause_and_context() -> BaseException:
    cause = _SecondError("second")
    try:
        try:
            raise _FirstError("first")
        except _FirstError:
            raise _ThirdError("third") from cause
    except _ThirdError as error:
        return error


def _group_at_the_top() -> BaseException:
    try:
        raise ExceptionGroup("group", [_FirstError("member")])
    except ExceptionGroup as error:
        return error


def _group_from_a_cause() -> BaseException:
    try:
        try:
            raise _FirstError("first")
        except _FirstError as first:
            raise ExceptionGroup("group", [_SecondError("member")]) from first
    except ExceptionGroup as error:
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
    (_cause_and_context, "_ThirdError", "_SecondError"),
    (_group_at_the_top, "ExceptionGroup", "ExceptionGroup"),
    (_group_from_a_cause, "ExceptionGroup", "_FirstError"),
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
        context, a chain of three, a cause beside a context, an exception group or a cycle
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
    assert printed is not None
    closing = next(
        line
        for line in printed.splitlines()
        if line and not line.startswith((" ", "Traceback", "The above", "During"))
    )
    record = _record_of(error)

    # THEN
    assert closing.rsplit(".", maxsplit=1)[-1] == record.root_cause_type  # type: ignore[attr-defined]


def test_an_unreadable_chain_ends_the_walk_where_it_was_reached(monkeypatch: pytest.MonkeyPatch):
    """
    GIVEN an exception whose ``__cause__`` raises when read
    WHEN the first exception is looked up and the handler logs it
    THEN the walk returns the exception itself and the record is written with a
        ``root_cause_type`` equal to its ``exception_type``
    """
    # GIVEN
    # pytest's own root handler prints the traceback with the standard library, which reads the
    # cause too, so the record stays on the logger the handler writes to.
    monkeypatch.setattr(logging.getLogger("api.exception"), "propagate", False)
    error = _UnreadableChainError("unreadable")

    # WHEN
    reached = first_exception(error)
    record = _record_of(error)

    # THEN
    assert reached is error
    assert record.root_cause_type == record.exception_type  # type: ignore[attr-defined]


def test_a_link_that_cannot_be_read_ends_the_walk_at_the_last_one_read(
    monkeypatch: pytest.MonkeyPatch,
):
    """
    GIVEN an exception raised from a cause whose own ``__cause__`` raises when read
    WHEN the first exception is looked up and the handler logs it
    THEN the walk returns that cause and the record names its type as ``root_cause_type``,
        beside the type of the exception itself as ``exception_type``
    """
    # GIVEN
    monkeypatch.setattr(logging.getLogger("api.exception"), "propagate", False)
    unreadable = _UnreadableChainError("unreadable")
    error = _FirstError("first")
    error.__cause__ = unreadable

    # WHEN
    reached = first_exception(error)
    record = _record_of(error)

    # THEN
    assert reached is unreadable
    assert record.exception_type == "_FirstError"  # type: ignore[attr-defined]
    assert record.root_cause_type == "_UnreadableChainError"  # type: ignore[attr-defined]
