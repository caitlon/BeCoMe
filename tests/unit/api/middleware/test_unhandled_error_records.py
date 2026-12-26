"""Tests of what the log record and the Sentry event of an unhandled exception hold.

An exception no handler maps ends in ``UnhandledErrorMiddleware``, which reports it to Sentry
and logs it as ``unhandled_exception``. The exception raised here has a cause, a context
below the cause and a note, each holding text that must stay out of what leaves the process.
The text is built at run time, so no source line printed in a traceback holds it. Each record
is rendered while it is emitted, by the formatters of the application's handlers, because the
chain of an exception can be cleared once the request is over.
"""

import json
import uuid
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from typing import NoReturn

import httpx
import pytest
import sentry_sdk
from fastapi.testclient import TestClient

from api.observability.logging_config import JsonLogFormatter, SafeTextFormatter
from tests.shared.emitted_records import Emitted, emitted_records, the_record
from tests.shared.sentry_capture import KeepEnvelopes

_PATH = "/api/v1/test-unhandled-records"
_ORIGIN = "https://app.example.com"
_REQUEST_ID = "req-unhandled-records"
_RAISED_TYPES = ("ValueError", "_CauseError", "_ContextError")
_FRAME_FUNCTIONS = ("_unmapped_route", "_service_that_fails")


class _CauseError(Exception):
    """The cause of the exception the service raises."""


class _ContextError(Exception):
    """The exception that was being handled when the cause was raised."""


@dataclass(frozen=True)
class _Texts:
    """The text each exception of the chain holds, one value per place."""

    raised: str
    cause: str
    context: str
    note: str

    def all(self) -> dict[str, str]:
        """Return the texts by the place that holds them."""
        return {
            "message": self.raised,
            "cause": self.cause,
            "context": self.context,
            "note": self.note,
        }


def _service_that_fails(texts: _Texts) -> NoReturn:
    """Raise an unmapped ValueError with a cause, an implicit context below it and a note."""
    try:
        try:
            raise _ContextError(f"context says {texts.context}")
        except _ContextError:
            raise _CauseError(f"cause says {texts.cause}")  # noqa: B904 - the context is implicit
    except _CauseError as cause:
        error = ValueError(f"message says {texts.raised}")
        error.add_note(f"note says {texts.note}")
        raise error from cause


@pytest.fixture
def texts() -> _Texts:
    """Four texts that occur nowhere in the code."""
    return _Texts(
        **{label: f"{label}-{uuid.uuid4().hex}" for label in ("raised", "cause", "context", "note")}
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path, texts: _Texts) -> Iterator[TestClient]:
    """The app, built outside the repository's .env, with one route whose service fails."""
    from api.config import get_settings
    from api.main import create_app

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
    monkeypatch.setenv("CORS_ORIGINS", f'["{_ORIGIN}"]')
    get_settings.cache_clear()
    app = create_app()

    @app.get(_PATH)
    def _unmapped_route() -> None:
        _service_that_fails(texts)

    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        get_settings.cache_clear()


def _get(client: TestClient) -> httpx.Response:
    """Call the failing route with a correlation id."""
    return client.get(_PATH, headers={"X-Request-ID": _REQUEST_ID})


@dataclass(frozen=True)
class _Unhandled:
    """The response of a failed request and the record of it, as each handler wrote it."""

    response: httpx.Response
    written: dict[str, Emitted]


@pytest.fixture
def unhandled(client: TestClient) -> _Unhandled:
    """Call the failing route, rendering the record with the text and the JSON formatter."""
    formatters = {
        "text": SafeTextFormatter("%(name)s %(levelname)s %(message)s"),
        "json": JsonLogFormatter(),
    }
    with ExitStack() as stack:
        readers = {
            name: stack.enter_context(emitted_records(["api.exception"], [formatter]))
            for name, formatter in formatters.items()
        }
        response = _get(client)
    written = {name: the_record(read(), "unhandled_exception") for name, read in readers.items()}
    return _Unhandled(response, written)


def _traceback(formatter: str, emitted: Emitted) -> str:
    """Return the traceback the named formatter wrote, apart from the rest of the record."""
    if formatter == "json":
        return json.loads(emitted.text.splitlines()[0])["exception"]
    return emitted.record.exc_text or ""


class TestTheResponse:
    """The client of a failed request sees nothing of the exception."""

    def test_the_response_is_the_opaque_500(self, unhandled: _Unhandled):
        """
        GIVEN a route whose service raises an unmapped exception with text in its chain
        WHEN the route is called
        THEN the response is a 500 with exactly the fixed detail
        """
        assert unhandled.response.status_code == 500
        assert unhandled.response.json() == {"detail": "Internal server error"}


class TestTheRecordOfTheFailure:
    """The record of an unhandled exception says what failed and where, and not the text."""

    def test_no_formatter_writes_the_text_of_the_chain(self, unhandled: _Unhandled, texts: _Texts):
        """
        GIVEN an unmapped exception whose message, cause, context and note each hold text
        WHEN the record is rendered as it is emitted by the text and the JSON formatter
        THEN neither output, the cached traceback, the message, the arguments or the extra
            fields hold any of the four texts
        """
        assert unhandled.written
        for formatter, emitted in unhandled.written.items():
            for place, text in texts.all().items():
                assert text not in emitted.text, f"the {formatter} output holds the {place} text"

    def test_the_traceback_names_each_type_and_the_frames(self, unhandled: _Unhandled):
        """
        GIVEN an unmapped exception with a cause and a context below it
        WHEN the record is rendered as it is emitted by the text and the JSON formatter
        THEN the traceback names the type of each exception of the chain and the functions of
            the route and of the service
        """
        assert unhandled.written
        for formatter, emitted in unhandled.written.items():
            printed = _traceback(formatter, emitted)
            for expected in (*_RAISED_TYPES, *_FRAME_FUNCTIONS):
                assert expected in printed, f"the {formatter} traceback lacks {expected}"

    def test_the_record_carries_the_request_id(self, unhandled: _Unhandled):
        """
        GIVEN a request with a correlation id
        WHEN its route raises an unmapped exception
        THEN the record, and both of its renderings, carry that request id
        """
        assert unhandled.written
        for formatter, emitted in unhandled.written.items():
            assert emitted.record.request_id == _REQUEST_ID  # type: ignore[attr-defined]
            assert _REQUEST_ID in emitted.text, f"the {formatter} output lacks the request id"


class TestTheSentryEventOfTheFailure:
    """The event of an unhandled exception says what failed and where, and not the text."""

    @staticmethod
    def _kept(
        client: TestClient, sentry_events: Callable[[], KeepEnvelopes]
    ) -> tuple[KeepEnvelopes, list[dict]]:
        """Call the failing route and return the transport and the exceptions it received."""
        _get(client)
        sentry_sdk.flush()
        kept = sentry_events()
        values = [
            value
            for event in kept.items("event")
            for value in (event.get("exception") or {}).get("values", [])
        ]
        return kept, values

    def test_no_envelope_holds_the_text_of_the_chain(
        self, client: TestClient, sentry_events: Callable[[], KeepEnvelopes], texts: _Texts
    ):
        """
        GIVEN Sentry started by the app's own initialisation and an unmapped exception whose
            message, cause, context and note each hold text
        WHEN the route is called
        THEN an event with the exception reached Sentry and no envelope item holds any text
        """
        kept, values = self._kept(client, sentry_events)

        assert values
        sent = kept.serialized()
        for place, text in texts.all().items():
            assert text not in sent, f"the sent items hold the {place} text"

    def test_the_event_keeps_each_type_with_its_frames(
        self, client: TestClient, sentry_events: Callable[[], KeepEnvelopes]
    ):
        """
        GIVEN Sentry started by the app's own initialisation and an unmapped exception with a
            cause and a context below it
        WHEN the route is called
        THEN the event holds each type of the chain, each with a stacktrace that has frames,
            and the raised exception's frames name the route and the service
        """
        _, values = self._kept(client, sentry_events)

        by_type = {value["type"]: value for value in values}
        assert set(_RAISED_TYPES) <= set(by_type), sorted(by_type)
        for name in _RAISED_TYPES:
            assert by_type[name].get("stacktrace", {}).get("frames"), name
        functions = {frame["function"] for frame in by_type["ValueError"]["stacktrace"]["frames"]}
        assert set(_FRAME_FUNCTIONS) <= functions
