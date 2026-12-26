"""Tests of which events ``filter_event`` drops as repeats of a reported failure."""

import logging
from typing import Any
from unittest.mock import patch

import pytest

from api.observability.error_hooks import LifespanFailedError
from api.observability.sentry_filter import filter_event

_STAND_IN = f"api.observability.error_hooks.LifespanFailedError: {LifespanFailedError.MESSAGE}"
_TRACEBACK = 'Traceback (most recent call last):\n  File "a.py", line 1, in b\n'
_CANCELLED = f"{_TRACEBACK}asyncio.exceptions.CancelledError\n"


def _record_hint(message: str, name: str = "uvicorn.error", exc_info: Any = None) -> dict[str, Any]:
    """Return the hint the SDK's logging integration passes for an ERROR record."""
    record = logging.LogRecord(name, logging.ERROR, "on.py", 121, message, None, exc_info)
    return {"log_record": record}


class TestDropped:
    """An event that only repeats the failure the lifespan has logged is not sent."""

    @pytest.mark.parametrize(
        "message",
        [
            f"{_TRACEBACK}{_STAND_IN}\n",
            "Application startup failed. Exiting.",
            "Application shutdown failed. Exiting.",
            _CANCELLED,
            f"{_CANCELLED.rstrip()}: by the server\n",
        ],
    )
    def test_the_servers_own_records_of_it_are_dropped(self, message):
        """
        GIVEN a record uvicorn writes after the lifespan has failed or was cancelled
        WHEN its event reaches the hook
        THEN the event is dropped
        """
        assert filter_event({}, _record_hint(message)) is None

    def test_the_exception_raised_in_its_place_is_dropped(self):
        """
        GIVEN the exception the lifespan raises in place of the failure
        WHEN the SDK's middleware reports it
        THEN the event is dropped
        """
        exc = LifespanFailedError()

        assert filter_event({}, {"exc_info": (type(exc), exc, None)}) is None


class TestKept:
    """Any other event passes, however close it is to a repeat."""

    @pytest.mark.parametrize(
        "hint",
        [
            {},
            {"exc_info": (RuntimeError, RuntimeError("x"), None)},
            _record_hint(f"{_TRACEBACK}RuntimeError: x\n"),
            _record_hint(f"{_TRACEBACK}{_STAND_IN}\n\n{_TRACEBACK}RuntimeError: x\n"),
            _record_hint(_STAND_IN, name="api.main"),
            _record_hint(_CANCELLED, name="asyncio"),
            _record_hint(_CANCELLED, exc_info=(RuntimeError, RuntimeError("x"), None)),
            _record_hint("Application startup failed. Exiting. Port in use"),
        ],
    )
    def test_the_event_is_returned(self, hint):
        """
        GIVEN an event that is not one of the repeats
        WHEN it reaches the hook
        THEN the same event is returned
        """
        event: Any = {"message": "kept"}

        assert filter_event(event, hint) is event

    def test_a_cancellation_in_a_worker_process_is_kept(self):
        """
        GIVEN a server with several workers, each a child process whose exception nothing captures
        WHEN the traceback of its cancelled lifespan reaches the hook
        THEN the event is returned, because it is the only one of that failure
        """
        event: Any = {"message": "kept"}

        with patch(
            "api.observability.sentry_filter.multiprocessing.parent_process", return_value=object()
        ):
            assert filter_event(event, _record_hint(_CANCELLED)) is event
