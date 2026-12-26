"""Tests of the opt-in that lets a class keep the first line of its message.

A class marked with ``keeps_its_message`` is for messages built from type names, code places,
counts and the names an operator chose. Only the exact class keeps its message in a traceback.
"""

import logging
import sys
import uuid

import pytest

from api.assistant.errors import AssistantTurnFailedError, MissingFileError, SetupError
from api.assistant.rag.store import CollectionUnavailableError
from api.db import error_text
from api.db.error_text import (
    ExcInfo,
    format_exception_safely,
    keeps_its_message,
    kept_message,
)
from api.observability.logging_config import JsonLogFormatter, SafeTextFormatter

_MODULE = __name__

# Every class that may keep its message, with the reason. A class joins only with a message that
# holds nothing a user, a row, a file's content or another exception wrote.
_MAY_KEEP = {
    AssistantTurnFailedError: "names the type and the place of the exception it stands in for",
    SetupError: "tells the operator which setting, file, argument or count stopped the run",
    CollectionUnavailableError: "names the collection a setting or an argument gave",
    MissingFileError: "names the path a setting or an argument gave",
}


class _PlacesError(Exception):
    """An exception whose message is built from a type name and a place."""


class _SubPlacesError(_PlacesError):
    """A subclass of the marked class, which is not marked itself."""


class _BadStringPlacesError(Exception):
    """A marked class whose own text cannot be computed."""

    def __str__(self) -> str:
        raise RuntimeError("no text")


@pytest.fixture(autouse=True)
def _marks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test its own copy of the set, so a mark made here does not outlive it."""
    monkeypatch.setattr(
        error_text, "_KEEPING_THEIR_MESSAGE", set(error_text._KEEPING_THEIR_MESSAGE)
    )


@pytest.fixture
def text() -> str:
    """A text that occurs nowhere in the code."""
    return f"secret-{uuid.uuid4().hex}"


def _raised(error: BaseException) -> ExcInfo:
    """Raise ``error`` and return ``sys.exc_info()``."""
    try:
        raise error
    except BaseException:
        return sys.exc_info()


def test_only_the_listed_classes_keep_their_message():
    """
    GIVEN the module that defines the assistant's errors is imported
    WHEN the set of classes that keep their message is read
    THEN it holds the listed classes and no other, so a new mark needs a reason here
    """
    assert set(_MAY_KEEP) == error_text._KEEPING_THEIR_MESSAGE


@pytest.mark.parametrize("kind", [SetupError, MissingFileError])
def test_a_setup_error_is_a_value_error_that_drops_what_is_behind_it(kind, text: str):
    """
    GIVEN a setup error raised over another exception that holds a text
    WHEN its traceback is formatted
    THEN the setup error's own message is there and the other exception's is not
    """
    try:
        try:
            raise RuntimeError(text)
        except RuntimeError:
            raise kind("set THIS_SETTING")  # noqa: B904 - the context is what the test needs
    except ValueError:
        printed = format_exception_safely(sys.exc_info())

    assert printed is not None
    assert printed.endswith(f"{kind.__name__}: set THIS_SETTING")
    assert text not in printed


class TestAMarkedClass:
    """The exact class keeps the first line of its message and nothing else."""

    def test_the_closing_line_holds_the_first_line_of_the_message(self, text: str):
        """
        GIVEN a marked class raised with a two-line message and a note
        WHEN its traceback is formatted
        THEN the closing line is the qualified type and the first line of the message
        AND the second line and the note are not printed
        """
        keeps_its_message(_PlacesError)
        error = _PlacesError(f"failed on KeyError at module.py:7\nsecond {text}")
        error.add_note(f"note {text}")

        printed = format_exception_safely(_raised(error))

        assert printed is not None
        assert (
            printed.splitlines()[-1] == f"{_MODULE}._PlacesError: failed on KeyError at module.py:7"
        )
        assert text not in printed

    def test_a_subclass_prints_its_type_only(self, text: str):
        """
        GIVEN a marked class and a subclass of it that is not marked
        WHEN the subclass is raised with a message and formatted
        THEN the closing line is its type alone, and its kept message is None
        """
        keeps_its_message(_PlacesError)
        error = _SubPlacesError(f"failed at {text}")

        printed = format_exception_safely(_raised(error))

        assert printed is not None
        assert printed.splitlines()[-1] == f"{_MODULE}._SubPlacesError"
        assert kept_message(error) is None
        assert text not in printed

    def test_a_marked_subclass_keeps_its_own_message(self):
        """
        GIVEN a subclass that is marked itself
        WHEN it is formatted
        THEN it keeps its message
        """
        keeps_its_message(_SubPlacesError)

        assert kept_message(_SubPlacesError("raised at module.py:3")) == "raised at module.py:3"

    def test_a_str_that_raises_prints_the_type_only(self, text: str):
        """
        GIVEN a marked class whose ``__str__`` raises
        WHEN its traceback is formatted
        THEN it does not raise and the closing line is the type alone
        """
        keeps_its_message(_BadStringPlacesError)

        printed = format_exception_safely(_raised(_BadStringPlacesError(text)))

        assert printed is not None
        assert printed.splitlines()[-1] == f"{_MODULE}._BadStringPlacesError"
        assert text not in printed

    def test_an_empty_message_prints_the_type_only(self):
        """
        GIVEN a marked class raised without a message
        WHEN its traceback is formatted
        THEN the closing line is the type alone, without a colon
        """
        keeps_its_message(_PlacesError)

        printed = format_exception_safely(_raised(_PlacesError()))

        assert printed is not None
        assert printed.splitlines()[-1] == f"{_MODULE}._PlacesError"

    @pytest.mark.parametrize("formatter", [SafeTextFormatter, JsonLogFormatter])
    def test_the_formatters_write_the_message_and_not_the_note(
        self, text: str, formatter: type[logging.Formatter]
    ):
        """
        GIVEN a record with a marked exception that has a note
        WHEN the text and the JSON formatter write it
        THEN the first line of the message is there and the note is not
        """
        keeps_its_message(_PlacesError)
        error = _PlacesError("failed on KeyError at module.py:7")
        error.add_note(f"note {text}")
        record = logging.LogRecord("api.x", logging.ERROR, __file__, 1, "x", None, _raised(error))

        written = formatter().format(record)

        assert "failed on KeyError at module.py:7" in written
        assert text not in written


class TestTheChainOfAStreamThatFailedAfterItStarted:
    """The chain Starlette raises once a stream's response has started, as the formatters write it."""

    @pytest.mark.parametrize("formatter", [SafeTextFormatter, JsonLogFormatter])
    def test_the_failed_turn_keeps_its_message_and_starlettes_text_is_absent(
        self, formatter: type[logging.Formatter]
    ):
        """
        GIVEN a handled error replaced by the failed-turn error raised from none, and a runtime
            error raised from that, as Starlette does
        WHEN a record that holds the chain is written by the text and the JSON formatter
        THEN the failed-turn line holds its type and place, the runtime error's line is its
            class alone, and Starlette's text is absent
        """
        starlette_text = "Caught handled exception, " + "but response already started."
        try:
            try:
                raise ValueError("handled")
            except ValueError:
                raise AssistantTurnFailedError("ValueError", "api/x.py:1") from None
        except AssistantTurnFailedError as failed:
            try:
                raise RuntimeError(starlette_text) from failed
            except RuntimeError:
                exc_info = sys.exc_info()
        record = logging.LogRecord("api.x", logging.ERROR, __file__, 1, "failed", None, exc_info)

        written = formatter().format(record)
        lines = (record.exc_text or "").splitlines()

        assert (
            "api.assistant.errors.AssistantTurnFailedError: "
            "a chat turn failed on ValueError raised at api/x.py:1"
        ) in lines
        assert lines[-1] == "RuntimeError"
        assert starlette_text not in written
