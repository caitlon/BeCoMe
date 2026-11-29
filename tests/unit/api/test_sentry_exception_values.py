"""Tests that an error event names each exception by its type and carries no message.

The message of an exception can hold what a user wrote or what a row held, wherever the
exception was raised. The filter blanks the ``value`` of every entry of ``exception.values``
and keeps only the reduced text of a database error. Each text is built at run time, so no
source line in a frame holds it.
"""

import copy
import logging
import sys
import uuid
from collections.abc import Callable
from typing import Any

import pytest
import sentry_sdk
from sentry_sdk.utils import event_from_exception

from api.db import error_text
from api.sentry_filter import CONNECTION_FAILURE_TAG, scrub_request_data
from tests.shared.database_errors import (
    SENTINEL as DATABASE_SENTINEL,
)
from tests.shared.database_errors import (
    psycopg2_connection_refused,
    psycopg3_unique_violation,
    raised,
)
from tests.shared.sentry_capture import KeepEnvelopes

_OPTIONS = {
    "include_local_variables": False,
    "include_source_context": True,
    "max_value_length": 1024,
}


class _CustomError(Exception):
    """An exception of the application, whose module the event names."""


@pytest.fixture
def text() -> str:
    """A text that occurs nowhere in the code."""
    return f"secret-{uuid.uuid4().hex}"


def _chain(text: str) -> BaseException:
    """Return a custom error raised from a key error that was raised while handling a context."""
    try:
        try:
            try:
                raise LookupError(f"context {text}")
            except LookupError:
                raise KeyError(f"cause {text}")  # noqa: B904 - the context is implicit
        except KeyError as cause:
            error = _CustomError(f"message {text}")
            error.add_note(f"note {text}")
            raise error from cause
    except _CustomError as caught:
        return caught
    raise AssertionError("unreachable")


def _group(text: str) -> BaseException:
    """Return an exception group with a nested group, raised so that it has a traceback."""
    try:
        raise ExceptionGroup(
            f"outer {text}",
            [_CustomError(f"member {text}"), ExceptionGroup(f"inner {text}", [KeyError(text)])],
        )
    except ExceptionGroup as caught:
        return caught
    raise AssertionError("unreachable")


def _values(kept: KeepEnvelopes) -> list[dict[str, Any]]:
    """Return every exception entry of every error event the transport kept."""
    return [
        value
        for event in kept.items("event")
        for value in (event.get("exception") or {}).get("values", [])
    ]


def _names_only_types(values: list[dict[str, Any]], types: set[str]) -> None:
    """Assert the entries hold the types, each with frames, a blank value and its module."""
    assert types <= {value["type"] for value in values}
    for value in values:
        assert value["value"] == ""
        assert value.get("stacktrace", {}).get("frames"), value["type"]
        if value["type"] == "_CustomError":
            assert value["module"] == _CustomError.__module__


class TestEventsThroughTheTransport:
    """What reaches the in-memory transport, started by the application's own set-up."""

    def test_an_error_record_of_another_logger_carries_no_text(
        self, sentry_events: Callable[[], KeepEnvelopes], text: str
    ):
        """
        GIVEN Sentry started by the app's own initialisation and a record at ERROR of a service
            logger that holds an exception chain with text in every place
        WHEN the record is logged with its exception
        THEN an event with the chain reached Sentry, each entry keeps its type, module and
            frames with an empty value, and no envelope item holds the text
        """
        try:
            raise _chain(text)
        except _CustomError:
            logging.getLogger("api.service.projects").error("Lookup failed", exc_info=True)
        sentry_sdk.flush()

        kept = sentry_events()
        _names_only_types(_values(kept), {"_CustomError", "KeyError", "LookupError"})
        assert text not in kept.serialized()

    def test_a_captured_exception_chain_carries_no_text(
        self, sentry_events: Callable[[], KeepEnvelopes], text: str
    ):
        """
        GIVEN Sentry started by the app's own initialisation and an exception with a cause, a
            context below it and a note
        WHEN the exception is captured
        THEN each entry keeps its type, module and frames with an empty value, and no envelope
            item holds the text
        """
        sentry_sdk.capture_exception(_chain(text))
        sentry_sdk.flush()

        kept = sentry_events()
        _names_only_types(_values(kept), {"_CustomError", "KeyError", "LookupError"})
        assert text not in kept.serialized()

    def test_a_captured_exception_group_carries_no_text(
        self, sentry_events: Callable[[], KeepEnvelopes], text: str
    ):
        """
        GIVEN Sentry started by the app's own initialisation and an exception group with a
            nested group, each message holding text
        WHEN the group is captured
        THEN the entries of the group and of its members keep their types with an empty value,
            and no envelope item holds the text
        """
        sentry_sdk.capture_exception(_group(text))
        sentry_sdk.flush()

        kept = sentry_events()
        values = _values(kept)
        assert {"ExceptionGroup", "_CustomError", "KeyError"} <= {v["type"] for v in values}
        assert all(value["value"] == "" for value in values)
        assert text not in kept.serialized()

    def test_a_database_error_in_the_chain_keeps_its_reduced_value(
        self, sentry_events: Callable[[], KeepEnvelopes], text: str
    ):
        """
        GIVEN Sentry started by the app's own initialisation and an application error raised
            from a statement error that was raised from a driver error
        WHEN the application error is captured
        THEN the database entries keep their reduced text and the application error is blank
        AND no envelope item holds the text or the row value
        """
        wrapped, orig = psycopg3_unique_violation()
        _, inner, _ = raised(wrapped, orig)
        try:
            raise _CustomError(f"signup failed for {text}") from inner
        except _CustomError:
            exc_info = sys.exc_info()
        assert exc_info[1] is not None

        sentry_sdk.capture_exception(exc_info[1])
        sentry_sdk.flush()

        kept = sentry_events()
        by_type = {value["type"]: value["value"] for value in _values(kept)}
        assert by_type["_CustomError"] == ""
        assert by_type["IntegrityError"].startswith("(psycopg.errors.UniqueViolation)")
        assert by_type["UniqueViolation"].startswith("duplicate key value violates")
        sent = kept.serialized()
        assert text not in sent
        assert DATABASE_SENTINEL not in sent


def _event_with(values: list[dict[str, Any]]) -> Any:
    """Build an event that holds the given exception entries."""
    return {"exception": {"values": values}}


class TestTheFilterCalledDirectly:
    """``scrub_request_data`` blanks by default and restores only a database error."""

    def test_an_entry_the_hint_cannot_pair_is_blanked(self, text: str):
        """
        GIVEN entries of an application type and of a builtin type, and a hint that names an
            exception of another type
        WHEN the filter runs
        THEN every value is empty and the type, module and frames stay
        """
        frames = [{"function": "service", "lineno": 3}]
        event = _event_with(
            [
                {"type": "_CustomError", "module": "app.errors", "value": text},
                {"type": "ValueError", "value": text, "stacktrace": {"frames": frames}},
            ]
        )
        hint = {"exc_info": (RuntimeError, RuntimeError(text), None)}

        result = scrub_request_data(event, hint)

        entries = result["exception"]["values"]
        assert [entry["value"] for entry in entries] == ["", ""]
        assert (entries[0]["type"], entries[0]["module"]) == ("_CustomError", "app.errors")
        assert entries[1]["stacktrace"] == {"frames": frames}

    def test_an_entry_without_a_value_gets_an_empty_one(self):
        """
        GIVEN an entry that has no ``value`` key
        WHEN the filter runs
        THEN the key is set to the empty string
        """
        event = _event_with([{"type": "ValueError"}])

        result = scrub_request_data(event, {})

        assert result["exception"]["values"][0]["value"] == ""

    @pytest.mark.parametrize(
        "event",
        [
            {},
            {"exception": None},
            {"exception": {"values": "text"}},
            {"exception": {"values": [1]}},
        ],
        ids=["no-exception", "none", "values-not-a-list", "entry-not-a-dict"],
    )
    def test_an_event_of_an_unexpected_shape_passes_through(self, event: Any):
        """
        GIVEN an event with no exception data or exception data of an unexpected shape
        WHEN the filter runs
        THEN it is returned unchanged and nothing raises
        """
        expected = repr(event)

        assert repr(scrub_request_data(event, {})) == expected

    def test_a_non_database_entry_next_to_a_database_one_is_blanked(self, text: str):
        """
        GIVEN the event of an application error raised from a statement error and a driver
            error, with the hint of the exception
        WHEN the filter runs
        THEN the application error is blank and the database entries keep their reduced text
        """
        wrapped, orig = psycopg3_unique_violation()
        _, inner, _ = raised(wrapped, orig)
        try:
            raise _CustomError(f"signup failed for {text}") from inner
        except _CustomError:
            exc_info = sys.exc_info()
        event, hint = event_from_exception(exc_info, client_options=_OPTIONS)
        assert text in repr(event)

        result = scrub_request_data(event, hint)

        by_type = {value["type"]: value["value"] for value in result["exception"]["values"]}
        assert by_type["_CustomError"] == ""
        assert by_type["IntegrityError"].startswith("(psycopg.errors.UniqueViolation)")
        assert by_type["UniqueViolation"].startswith("duplicate key value violates")
        assert text not in repr(result)
        assert DATABASE_SENTINEL not in repr(result)

    def test_a_failed_connection_keeps_its_label_and_a_neighbour_is_blanked(self, text: str):
        """
        GIVEN the event of an application error raised from a refused connection
        WHEN the filter runs
        THEN the connection error keeps its reduced text and the tag, the neighbour is blank
        """
        wrapped, orig = psycopg2_connection_refused()
        _, inner, _ = raised(wrapped, orig)
        try:
            raise _CustomError(f"pool failed for {text}") from inner
        except _CustomError:
            exc_info = sys.exc_info()
        event, hint = event_from_exception(exc_info, client_options=_OPTIONS)

        result = scrub_request_data(event, hint)

        by_type = {value["type"]: value["value"] for value in result["exception"]["values"]}
        assert by_type["_CustomError"] == ""
        assert result["tags"][CONNECTION_FAILURE_TAG] == "refused"
        assert text not in repr(result)

    def test_a_non_dict_entry_is_left_and_the_dict_entries_are_still_paired(self, text: str):
        """
        GIVEN the event of an application error raised from a statement error and a driver
            error, with a non-dict entry put between the entries
        WHEN the filter runs
        THEN the non-dict entry is unchanged, the database entries keep their reduced text and
            the application error is blank
        """
        wrapped, orig = psycopg3_unique_violation()
        _, inner, _ = raised(wrapped, orig)
        try:
            raise _CustomError(f"signup failed for {text}") from inner
        except _CustomError:
            exc_info = sys.exc_info()
        event, hint = event_from_exception(exc_info, client_options=_OPTIONS)
        entries = event["exception"]["values"]
        assert len(entries) == 3
        stray = f"stray {text}"
        entries.insert(1, stray)

        result = scrub_request_data(event, hint)

        values = result["exception"]["values"]
        assert values[1] == stray
        by_type = {v["type"]: v["value"] for v in values if isinstance(v, dict)}
        assert by_type["_CustomError"] == ""
        assert by_type["IntegrityError"].startswith("(psycopg.errors.UniqueViolation)")
        assert by_type["UniqueViolation"].startswith("duplicate key value violates")

    def test_an_unreadable_chain_leaves_every_entry_blank_and_the_event_is_returned(
        self, text: str
    ):
        """
        GIVEN an event with entries that have frames and a hint whose exception has a
            ``__cause__`` that raises when read
        WHEN the filter runs
        THEN the event is returned, the value of each of these non-database entries is empty and
            the type and frames stay
        """

        class UnreadableChainError(Exception):
            @property
            def __cause__(self) -> BaseException | None:  # type: ignore[override]
                raise RuntimeError("unreadable")

        frames = [{"function": "service", "lineno": 3}]
        event = _event_with(
            [
                {"type": "KeyError", "value": text, "stacktrace": {"frames": frames}},
                {"type": "UnreadableChainError", "module": __name__, "value": text},
            ]
        )
        error = UnreadableChainError(text)
        hint = {"exc_info": (type(error), error, None)}

        result = scrub_request_data(event, hint)

        entries = result["exception"]["values"]
        assert [entry["value"] for entry in entries] == ["", ""]
        assert [entry["type"] for entry in entries] == ["KeyError", "UnreadableChainError"]
        assert entries[0]["stacktrace"] == {"frames": frames}
        assert text not in repr(result)

    def test_the_mechanism_of_every_entry_is_unchanged(self, text: str):
        """
        GIVEN the event of an application error raised from a statement error and a driver
            error, each entry with a mechanism
        WHEN the filter runs
        THEN every entry has the mechanism it had before
        """
        wrapped, orig = psycopg3_unique_violation()
        _, inner, _ = raised(wrapped, orig)
        try:
            raise _CustomError(f"signup failed for {text}") from inner
        except _CustomError:
            exc_info = sys.exc_info()
        event, hint = event_from_exception(exc_info, client_options=_OPTIONS)
        before = [copy.deepcopy(v.get("mechanism")) for v in event["exception"]["values"]]
        assert len(before) == 3
        assert all(before)

        result = scrub_request_data(event, hint)

        assert [v.get("mechanism") for v in result["exception"]["values"]] == before


class _PlacesError(Exception):
    """An exception whose message is built from a type name and a place."""


class _SubPlacesError(_PlacesError):
    """A subclass of the marked class, which is not marked itself."""


class _BadStringPlacesError(Exception):
    """A marked class whose own text cannot be computed."""

    def __str__(self) -> str:
        raise RuntimeError("no text")


class TestAMarkedClassInAnEvent:
    """An exception of a class that keeps its message gives its first line as the value."""

    @pytest.fixture(autouse=True)
    def _marked(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Mark the class for one test, in a copy of the set that goes away with it."""
        marked = set(error_text._KEEPING_THEIR_MESSAGE)
        monkeypatch.setattr(error_text, "_KEEPING_THEIR_MESSAGE", marked)
        error_text.keeps_its_message(_PlacesError)
        error_text.keeps_its_message(_BadStringPlacesError)

    @staticmethod
    def _event_of(error: BaseException) -> tuple[Any, Any]:
        try:
            raise error
        except BaseException:
            return event_from_exception(sys.exc_info(), client_options=_OPTIONS)

    def test_the_paired_entry_keeps_the_first_line_and_not_the_note(self, text: str):
        """
        GIVEN the event of a marked exception with a two-line message and a note
        WHEN the filter runs
        THEN the entry's value is the first line of the message alone
        """
        error = _PlacesError(f"failed on KeyError at module.py:7\nsecond {text}")
        error.add_note(f"note {text}")
        event, hint = self._event_of(error)
        assert text in repr(event)

        result = scrub_request_data(event, hint)

        assert [v["value"] for v in result["exception"]["values"]] == [
            "failed on KeyError at module.py:7"
        ]
        assert text not in repr(result)

    def test_a_subclass_is_blanked(self, text: str):
        """
        GIVEN the event of an exception of a subclass of the marked class
        WHEN the filter runs
        THEN the entry's value is empty
        """
        event, hint = self._event_of(_SubPlacesError(f"failed at {text}"))

        result = scrub_request_data(event, hint)

        assert result["exception"]["values"][0]["value"] == ""

    def test_an_entry_the_hint_cannot_pair_is_blanked(self):
        """
        GIVEN the event of a marked exception and a hint that names no exception
        WHEN the filter runs
        THEN the entry's value is empty
        """
        event, _ = self._event_of(_PlacesError("failed at module.py:7"))

        result = scrub_request_data(event, {})

        assert result["exception"]["values"][0]["value"] == ""

    def test_the_event_through_the_transport_holds_the_message_and_no_note(
        self, sentry_events: Callable[[], KeepEnvelopes], text: str
    ):
        """
        GIVEN Sentry started by the app's own initialisation and a marked exception with a note
        WHEN the exception is captured
        THEN the envelope holds the first line of the message and not the note
        """
        error = _PlacesError("failed on KeyError at module.py:7")
        error.add_note(f"note {text}")
        try:
            raise error
        except _PlacesError:
            sentry_sdk.capture_exception()
        sentry_sdk.flush()

        kept = sentry_events()
        assert [v["value"] for v in _values(kept)] == ["failed on KeyError at module.py:7"]
        assert text not in kept.serialized()

    @pytest.mark.parametrize(
        "error",
        [_PlacesError(""), _BadStringPlacesError()],
        ids=["empty-message", "str-raises"],
    )
    def test_a_message_that_gives_no_line_is_blanked(self, error: BaseException):
        """
        GIVEN the event of a marked exception whose message is empty or cannot be computed
        WHEN the filter runs
        THEN the entry's value is the empty string and nothing raises
        """
        event, hint = self._event_of(error)

        result = scrub_request_data(event, hint)

        assert [v["value"] for v in result["exception"]["values"]] == [""]

    def test_a_marked_exception_in_a_chain_keeps_its_line_and_its_neighbours_are_blank(
        self, text: str
    ):
        """
        GIVEN the event of an application error raised from a marked exception that was raised
            from a key error, each with text in its message
        WHEN the filter runs
        THEN only the marked entry has a value, its first line, and the others are empty
        """
        try:
            try:
                try:
                    raise KeyError(f"cause {text}")
                except KeyError as root:
                    raise _PlacesError(f"failed at module.py:7\nsecond {text}") from root
            except _PlacesError as marked:
                raise _CustomError(f"outer {text}") from marked
        except _CustomError:
            event, hint = event_from_exception(sys.exc_info(), client_options=_OPTIONS)
        assert text in repr(event)

        result = scrub_request_data(event, hint)

        by_type = {v["type"]: v["value"] for v in result["exception"]["values"]}
        assert by_type == {
            "KeyError": "",
            "_PlacesError": "failed at module.py:7",
            "_CustomError": "",
        }
        assert text not in repr(result)
