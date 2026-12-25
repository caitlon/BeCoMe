"""Unit tests for the HTTP handlers of the assistant's chat errors."""

import json
import logging
from unittest.mock import MagicMock

import pytest

from api.assistant.errors import (
    AssistantBusyError,
    AssistantError,
    AssistantNotFoundError,
    AssistantRateLimitedError,
    AssistantUnavailableError,
    AssistantUpstreamError,
)
from api.assistant.exception_handlers import (
    assistant_busy_handler,
    assistant_error_handler,
    assistant_not_found_handler,
    assistant_rate_limited_handler,
    assistant_unavailable_handler,
    assistant_upstream_handler,
)

_PRIVATE_TEXT = "what is the compromise value of my private project"


def _request() -> MagicMock:
    """Build a request stand-in carrying only what the handlers read."""
    request = MagicMock()
    request.state.request_id = "req-1"
    request.url.path = "/api/v1/assistant/chat"
    return request


class TestAssistantExceptionHandlers:
    """Each chat error answers with its own status and a fixed public body."""

    @pytest.mark.parametrize(
        ("handler", "exc", "status_code", "body", "event"),
        [
            (
                assistant_rate_limited_handler,
                AssistantRateLimitedError(_PRIVATE_TEXT, retry_after=90),
                429,
                {"detail": "Too many assistant messages. Please try again later."},
                "assistant_rate_limited",
            ),
            (
                assistant_rate_limited_handler,
                AssistantRateLimitedError(_PRIVATE_TEXT, retry_after=90, reason="address"),
                429,
                {"detail": "Too many assistant messages. Please try again later."},
                "assistant_address_cap_reached",
            ),
            (
                assistant_busy_handler,
                AssistantBusyError(_PRIVATE_TEXT, retry_after=5, reason="process"),
                503,
                {
                    "detail": "The assistant is temporarily unavailable",
                    "code": "assistant_busy",
                },
                "assistant_concurrency_cap_reached",
            ),
            (
                assistant_unavailable_handler,
                AssistantUnavailableError(_PRIVATE_TEXT),
                503,
                {"detail": "The assistant is temporarily unavailable"},
                "assistant_unavailable",
            ),
            (
                assistant_upstream_handler,
                AssistantUpstreamError(_PRIVATE_TEXT),
                503,
                {"detail": "The assistant is temporarily unavailable"},
                "assistant_upstream_error",
            ),
            (
                assistant_not_found_handler,
                AssistantNotFoundError(f"{_PRIVATE_TEXT} returned 404"),
                404,
                {"detail": "Project not found"},
                "assistant_not_found",
            ),
            (
                assistant_error_handler,
                AssistantError(_PRIVATE_TEXT),
                500,
                {"detail": "Internal server error"},
                "assistant_error",
            ),
        ],
        ids=["rate_limited", "address_cap", "busy", "unavailable", "upstream", "not_found", "bare"],
    )
    def test_answers_with_the_status_and_detail_body(
        self, caplog, handler, exc, status_code, body, event
    ):
        """
        GIVEN a chat error whose message holds text that must not be echoed
        WHEN its handler runs
        THEN the response has the mapped status and the app's {"detail": ...} body, with a
             code only where a client has to tell the refusal apart, and the log record names an
             event without the error's own text
        """
        # GIVEN
        caplog.set_level(logging.DEBUG, logger="api.assistant")

        # WHEN
        response = handler(_request(), exc)

        # THEN
        assert response.status_code == status_code
        assert json.loads(bytes(response.body)) == body
        records = [r for r in caplog.records if getattr(r, "event", None) == event]
        assert len(records) == 1
        assert records[0].request_id == "req-1"
        assert _PRIVATE_TEXT not in records[0].getMessage()

    def test_the_rate_limited_answer_carries_retry_after(self):
        """
        GIVEN a rate-limited error holding 1234 seconds
        WHEN its handler runs
        THEN the 429 has a Retry-After header of that many whole seconds
        """
        # GIVEN
        exc = AssistantRateLimitedError(_PRIVATE_TEXT, retry_after=1234)

        # WHEN
        response = assistant_rate_limited_handler(_request(), exc)

        # THEN
        assert response.status_code == 429
        assert response.headers["Retry-After"] == "1234"

    def test_an_address_refusal_is_one_warning_with_no_user_address_or_reason_field(self, caplog):
        """
        GIVEN a rate-limited error raised by the per-address cap
        WHEN its handler runs
        THEN exactly one WARNING with the address event is written, the user's event is not, and
             the record carries no field that could name a user or an address
        """
        # GIVEN
        caplog.set_level(logging.DEBUG, logger="api.assistant")
        exc = AssistantRateLimitedError(_PRIVATE_TEXT, retry_after=90, reason="address")

        # WHEN
        response = assistant_rate_limited_handler(_request(), exc)

        # THEN
        assert response.headers["Retry-After"] == "90"
        records = [r for r in caplog.records if getattr(r, "event", None) is not None]
        (record,) = records
        assert record.event == "assistant_address_cap_reached"
        assert record.levelno == logging.WARNING
        for forbidden in (
            "user_id",
            "user",
            "ip",
            "address",
            "client_ip",
            "key",
            "reason",
            "addr",
            "ip_hash",
            "address_key",
        ):
            assert not hasattr(record, forbidden)

    def test_the_busy_answer_carries_retry_after(self):
        """
        GIVEN a busy error holding 1234 seconds
        WHEN its handler runs
        THEN the 503 has a Retry-After header of that many seconds
        """
        # GIVEN
        exc = AssistantBusyError(_PRIVATE_TEXT, retry_after=1234, reason="user")

        # WHEN
        response = assistant_busy_handler(_request(), exc)

        # THEN
        assert response.status_code == 503
        assert response.headers["Retry-After"] == "1234"

    @pytest.mark.parametrize("reason", ["process", "user", "global"])
    def test_the_busy_body_is_the_same_for_every_limit(self, reason):
        """
        GIVEN a busy error refused by one of the three limits
        WHEN its handler runs
        THEN the body is the fixed detail and the one busy code, and nothing names the limit
        """
        # GIVEN
        exc = AssistantBusyError(_PRIVATE_TEXT, retry_after=5, reason=reason)

        # WHEN
        response = assistant_busy_handler(_request(), exc)

        # THEN
        assert json.loads(bytes(response.body)) == {
            "detail": "The assistant is temporarily unavailable",
            "code": "assistant_busy",
        }

    @pytest.mark.parametrize(
        ("reason", "event"),
        [
            ("process", "assistant_concurrency_cap_reached"),
            ("user", "assistant_concurrency_cap_reached"),
            ("global", "assistant_global_cap_reached"),
        ],
    )
    def test_a_refused_turn_is_logged_once_at_warning_with_the_limit_that_refused(
        self, caplog, reason, event
    ):
        """
        GIVEN a busy error refused by one of the three limits
        WHEN its handler runs
        THEN exactly one record is written, a WARNING since a full assistant is load and not a
             fault, with the event of that limit, naming it and no user
        """
        # GIVEN
        caplog.set_level(logging.DEBUG, logger="api.assistant")
        exc = AssistantBusyError(_PRIVATE_TEXT, retry_after=5, reason=reason)

        # WHEN
        assistant_busy_handler(_request(), exc)

        # THEN
        assert [(r.levelno, r.event, r.reason) for r in caplog.records] == [
            (logging.WARNING, event, reason)
        ]
        assert not hasattr(caplog.records[0], "user_id")

    def test_the_upstream_failure_is_logged_at_error(self, caplog):
        """
        GIVEN an AssistantUpstreamError
        WHEN its handler runs
        THEN the record is ERROR, since it marks a fault on the model side
        """
        # GIVEN
        caplog.set_level(logging.DEBUG, logger="api.assistant")

        # WHEN
        assistant_upstream_handler(_request(), AssistantUpstreamError("bad body"))

        # THEN
        assert [r.levelno for r in caplog.records] == [logging.ERROR]

    @pytest.mark.parametrize(
        ("handler", "exc", "level"),
        [
            (assistant_not_found_handler, AssistantNotFoundError(_PRIVATE_TEXT), logging.WARNING),
            (assistant_error_handler, AssistantError(_PRIVATE_TEXT), logging.ERROR),
        ],
        ids=["not_found", "bare"],
    )
    def test_the_fallback_handlers_log_the_type_and_never_the_text(
        self, caplog, handler, exc, level
    ):
        """
        GIVEN an escaped AssistantNotFoundError or bare AssistantError holding private text
        WHEN its handler runs
        THEN the body omits the text, and the one record has the level of the fault, names the
             exception type and carries the text in no field, argument or traceback
        """
        # GIVEN
        caplog.set_level(logging.DEBUG, logger="api.assistant")

        # WHEN
        response = handler(_request(), exc)

        # THEN
        assert _PRIVATE_TEXT.encode() not in bytes(response.body)
        (record,) = caplog.records
        assert record.levelno == level
        assert record.exception_type == type(exc).__name__
        assert record.exc_info is None
        assert _PRIVATE_TEXT not in repr(record.__dict__)

    def test_the_bare_error_record_names_where_it_was_raised_and_not_what_it_said(self, caplog):
        """
        GIVEN a bare AssistantError raised from a known line, with private text in its message
        WHEN its handler runs
        THEN the record's where is the file and line that raised it, and holds no text
        """
        # GIVEN
        caplog.set_level(logging.DEBUG, logger="api.assistant")
        try:
            raise AssistantError(_PRIVATE_TEXT)
        except AssistantError as exc:
            raised = exc

        # WHEN
        assistant_error_handler(_request(), raised)

        # THEN
        (record,) = caplog.records
        assert record.where.startswith("tests/unit/api/assistant/test_exception_handlers.py:")
        assert _PRIVATE_TEXT not in record.where
