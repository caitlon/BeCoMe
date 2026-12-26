"""Tests that the parameters of a statement stay out of what Sentry receives.

The SDK's SQLAlchemy integration puts a statement on a span, and the bound parameters into the
breadcrumb of the statement unless ``database_query_data`` is off. Both filter hooks are
replaced by pass-through functions, so the SDK's own setting is what is under test. The
statements run on an in-memory SQLite engine, so nothing leaves the process.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
import sentry_sdk
from sqlalchemy import create_engine, text

from api.observability.sentry_filter import data_collection
from tests.shared.sentry_capture import KeepEnvelopes, app_sentry

_PARAMETER = "parameter-sentinel-value"


def _pass_through(item: Any, hint: Any) -> Any:
    return item


@contextmanager
def _sentry_without_hooks(
    monkeypatch: pytest.MonkeyPatch, collect: dict[str, Any] | None = None
) -> Iterator[KeepEnvelopes]:
    """Start Sentry as the app does, with no filter hook, on a transport that keeps envelopes.

    ``collect`` replaces the app's ``data_collection`` option.
    """
    monkeypatch.setattr("api.main.filter_event", _pass_through)
    monkeypatch.setattr("api.main.scrub_span", _pass_through)
    if collect is not None:
        monkeypatch.setattr("api.main.data_collection", lambda: dict(collect))
    with app_sentry(sample_every_trace=True) as keep:
        yield keep


def _run_a_query_with_a_parameter() -> None:
    """Run a statement with a bound parameter inside a span, then capture a message.

    The message makes the SDK send an event with the breadcrumbs of the statement.
    """
    engine = create_engine("sqlite://")
    try:
        with sentry_sdk.start_span(name="query-probe"):
            with engine.connect() as connection:
                connection.execute(text("SELECT :value"), {"value": _PARAMETER})
            sentry_sdk.capture_message("query probe")
    finally:
        engine.dispose()
    sentry_sdk.flush()


class TestQueryData:
    """The parameters of a statement stay out of breadcrumbs and spans."""

    def test_the_sdk_records_a_parameter_when_set_to_collect_query_data(self, monkeypatch):
        """
        GIVEN Sentry started as the app does, with no filter hook and ``database_query_data`` on
        WHEN a statement with a bound parameter runs inside a span and a message is captured
        THEN the parameter is in the envelopes (so the check below can fail)
        """
        collect = {**data_collection(), "database_query_data": True}
        with _sentry_without_hooks(monkeypatch, collect) as keep:
            _run_a_query_with_a_parameter()

        assert _PARAMETER in keep.serialized()

    def test_a_bound_parameter_reaches_no_breadcrumb_and_no_span(self, monkeypatch):
        """
        GIVEN Sentry started as the app does, with no filter hook
        WHEN a statement with a bound parameter runs inside a span and a message is captured
        THEN the event, its breadcrumbs and the spans hold no parameter
        """
        with _sentry_without_hooks(monkeypatch) as keep:
            _run_a_query_with_a_parameter()

        assert keep.items("event")
        assert keep.spans()
        assert _PARAMETER not in keep.serialized()
