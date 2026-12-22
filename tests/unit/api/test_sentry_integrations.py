"""Tests of what the app's Sentry set-up does around the SDK, through the envelopes it sends.

The set-up passes a logging integration, switches four integrations off, attaches no stack to a
message and relies on the SDK's own integrations for dropping a duplicate event and, outside the
app's lifespan, for the unraisable-exception hook (inside it ``api/error_hooks.py`` logs an
unraisable exception and the logging integration reports it). Each test starts Sentry with the
app's own initialisation, hooks included, on a transport that keeps every envelope.
"""

import importlib.util
import logging
import sys
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from sentry_sdk.integrations.langchain import LangchainIntegration
from sentry_sdk.integrations.langgraph import LanggraphIntegration
from sentry_sdk.integrations.openai import OpenAIIntegration
from sentry_sdk.integrations.redis import RedisIntegration
from sentry_sdk.integrations.unraisablehook import _make_unraisable

from tests.shared.helpers import captured_log_records
from tests.shared.sentry_capture import KeepEnvelopes

_LOGGER = "api.sentry_probe"
_ADDRESS = "203.0.113.5"


@pytest.fixture
def probe_logger(caplog: pytest.LogCaptureFixture) -> Iterator[logging.Logger]:
    """A logger that passes INFO records, as the application's own loggers do."""
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        yield logging.getLogger(_LOGGER)


def _flushed(sentry_events: Callable[[], KeepEnvelopes]) -> KeepEnvelopes:
    sentry_sdk.flush()
    return sentry_events()


class TestLogging:
    """An ERROR record becomes an issue, an INFO record a breadcrumb, and none a Sentry log."""

    def test_an_error_record_becomes_one_event(self, sentry_events, probe_logger):
        """
        GIVEN Sentry started by the app's own initialisation
        WHEN a record without an exception is logged at ERROR
        THEN exactly one event reaches Sentry, with that message at level error
        """
        probe_logger.error("error record %s", "probe", extra={"event": "probe"})

        events = _flushed(sentry_events).items("event")

        assert len(events) == 1
        assert events[0]["level"] == "error"
        assert events[0]["logentry"]["message"] == "error record %s"
        assert events[0]["logentry"]["params"] == ["probe"]

    def test_an_error_record_with_an_exception_is_a_handled_logging_event(
        self, sentry_events, probe_logger
    ):
        """
        GIVEN Sentry started by the app's own initialisation
        WHEN a record with an exception is logged at ERROR
        THEN exactly one event reaches Sentry, carrying the exception with the mechanism
            ``logging``, handled
        """
        try:
            raise RuntimeError("the fault")
        except RuntimeError:
            probe_logger.exception("error record with an exception")

        events = _flushed(sentry_events).items("event")

        assert len(events) == 1
        mechanism = events[0]["exception"]["values"][-1]["mechanism"]
        assert (mechanism["type"], mechanism["handled"]) == ("logging", True)

    def test_a_warning_record_makes_no_event(self, sentry_events, probe_logger):
        """
        GIVEN Sentry started by the app's own initialisation
        WHEN a record is logged at WARNING
        THEN no event reaches Sentry
        """
        probe_logger.warning("warning record")

        assert _flushed(sentry_events).items("event") == []

    def test_an_info_record_is_a_breadcrumb_without_its_address(self, sentry_events, probe_logger):
        """
        GIVEN Sentry started by the app's own initialisation
        WHEN a record with an ``ip`` field is logged at INFO, and a later ERROR record makes an
            event
        THEN the INFO record is a breadcrumb of that event and not an event of its own
        AND the breadcrumb keeps its other fields and holds no address
        """
        probe_logger.info("info record", extra={"event": "info_probe", "ip": _ADDRESS})
        probe_logger.error("error record")

        kept = _flushed(sentry_events)

        events = kept.items("event")
        assert len(events) == 1
        crumbs = [
            crumb
            for crumb in events[0]["breadcrumbs"]["values"]
            if crumb.get("message") == "info record"
        ]
        assert [crumb["data"]["event"] for crumb in crumbs] == ["info_probe"]
        assert "ip" not in crumbs[0]["data"]
        assert _ADDRESS not in kept.serialized()

    def test_no_record_is_sent_as_a_sentry_log(self, sentry_events, probe_logger):
        """
        GIVEN Sentry started by the app's own initialisation
        WHEN records are logged at INFO and at ERROR
        THEN the envelopes hold no item of the type ``log``
        """
        probe_logger.info("info record")
        probe_logger.error("error record")

        kept = _flushed(sentry_events)

        assert kept.items("event")
        assert kept.items("log") == []

    def test_a_message_gets_no_stack_trace(self, sentry_events, probe_logger):
        """
        GIVEN Sentry started by the app's own initialisation
        WHEN a record without an exception is logged at ERROR
        THEN the event has no thread with a stack trace, so it stays grouped by its message
        """
        probe_logger.error("error record")

        (event,) = _flushed(sentry_events).items("event")

        assert "threads" not in event


class TestDisabledIntegrations:
    """The integrations that would report request keys or exception messages are off."""

    @pytest.mark.parametrize("package", ["langchain_core", "langgraph", "openai", "redis"])
    def test_the_packages_are_installed(self, package):
        """
        GIVEN the dependencies CI installs, the assistant extra included
        WHEN the import system looks for each package whose integration the app switches off
        THEN it finds the package, so the check below is not satisfied by its absence
        """
        assert importlib.util.find_spec(package) is not None

    @pytest.mark.parametrize(
        "integration",
        [RedisIntegration, LangchainIntegration, LanggraphIntegration, OpenAIIntegration],
        ids=lambda cls: cls.identifier,
    )
    @pytest.mark.usefixtures("sentry_events")
    def test_the_integration_is_off(self, integration):
        """
        GIVEN Sentry started by the app's own initialisation, with the packages installed
        WHEN the client is asked for each of the four integrations
        THEN none is enabled
        """
        assert sentry_sdk.get_client().get_integration(integration) is None


class _FailsWhenCollected:
    """An object whose finaliser raises, which the interpreter reports as unraisable."""

    def __init__(self, text: str) -> None:
        self._text = text

    def __del__(self) -> None:
        raise ValueError(self._text)


class TestUnraisableExceptions:
    """The message of an exception the interpreter could not raise stays out of the event."""

    def test_the_event_has_the_type_and_an_empty_value(self, sentry_events, monkeypatch):
        """
        GIVEN Sentry started by the app's own initialisation and the SDK's unraisable-exception
            hook installed as ``sys.unraisablehook``
        WHEN the finaliser of an object raises an exception whose message holds text
        THEN the event names the exception's type and its value is the empty string
        """
        text = f"unraisable-{uuid.uuid4().hex}"
        monkeypatch.setattr(sys, "unraisablehook", _make_unraisable(lambda unraisable: None))

        _FailsWhenCollected(text)

        kept = _flushed(sentry_events)
        (event,) = kept.items("event")
        (value,) = event["exception"]["values"]
        assert (value["type"], value["value"]) == ("ValueError", "")
        assert value["mechanism"]["type"] == "unraisablehook"
        assert text not in kept.serialized()


_UNHANDLED_PATH = "/api/v1/test-sentry-unhandled"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Iterator[TestClient]:
    """The app, built outside the repository's .env, with one route that raises."""
    from api.config import get_settings
    from api.main import create_app

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
    monkeypatch.setenv("CORS_ORIGINS", '["https://app.example.com"]')
    get_settings.cache_clear()
    app = create_app()

    @app.get(_UNHANDLED_PATH)
    def _unmapped_route() -> None:
        raise RuntimeError("the route failed")

    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        get_settings.cache_clear()


class TestDuplicateEvents:
    """An exception that is reported twice reaches Sentry once, as unhandled."""

    def test_an_unhandled_exception_makes_one_event_from_the_middleware(
        self, client, sentry_events
    ):
        """
        GIVEN Sentry started by the app's own initialisation and a route that raises an
            exception no handler maps
        WHEN the route is called
        THEN the handler writes an ERROR record for that exception
        AND exactly one event reaches Sentry, the report of the middleware, whose exception
            has the mechanism ``starlette``, unhandled
        """
        with captured_log_records("api.exception") as records:
            client.get(_UNHANDLED_PATH)
        sentry_sdk.flush()

        assert [record.levelno for record in records] == [logging.ERROR]
        events = sentry_events().items("event")
        assert len(events) == 1
        mechanism = events[0]["exception"]["values"][-1]["mechanism"]
        assert (mechanism["type"], mechanism["handled"]) == ("starlette", False)
