"""Tests for centralized logging configuration."""

import json
import logging
from logging.handlers import RotatingFileHandler
from unittest.mock import patch

import pytest

from api.config import Environment, Settings
from api.logging_config import (
    _EXTERNAL_LOG_LEVELS,
    JsonLogFormatter,
    SafeTextFormatter,
    setup_logging,
)
from api.logging_context import ContextFilter
from tests.shared.database_errors import (
    CONNECT_NAMES,
    SENTINEL,
    psycopg2_connection_refused,
    psycopg2_unique_violation,
    raised,
)

_CONFIGURED_LOGGERS = ("api", *_EXTERNAL_LOG_LEVELS)


@pytest.fixture(autouse=True)
def restore_configured_loggers():
    """Leave the process-wide loggers as the test found them.

    ``setup_logging`` attaches its handlers to real, process-wide loggers, and the
    Better Stack tests below call it with ``LogtailHandler`` patched, so what gets
    attached is a ``MagicMock``. Leaving the ``with patch(...)`` block detaches
    nothing, and a mock left in ``handlers`` makes ``record.levelno >= hdlr.level``
    raise ``TypeError`` inside ``logging`` itself for every later test in the same
    process that logs anything. Two of the six loggers involved are
    ``sqlalchemy.engine`` and ``httpx``, so the victims are most of the integration
    suite.

    Which tests those are depends on how xdist happened to distribute them, which is
    why this surfaced as 25 unrelated failures in one run at eight workers and in
    none at six or twelve. Restoring the loggers keeps the damage inside the test
    that caused it.
    """
    saved = {
        name: (
            list(logging.getLogger(name).handlers),
            logging.getLogger(name).level,
            logging.getLogger(name).propagate,
        )
        for name in _CONFIGURED_LOGGERS
    }
    yield
    for name, (handlers, level, propagate) in saved.items():
        logger = logging.getLogger(name)
        logger.handlers[:] = handlers
        logger.setLevel(level)
        logger.propagate = propagate


def _settings(
    environment=Environment.DEV,
    log_level="INFO",
    log_file=None,
    debug=False,
    betterstack_source_token=None,
    betterstack_ingesting_host=None,
    railway_environment_name=None,
):
    """Build a Settings instance valid across all environment profiles.

    ``railway_environment_name`` is passed under its ``RAILWAY_ENVIRONMENT_NAME``
    validation alias: the field declares one and the model does not set
    ``populate_by_name``, so the field name alone would be silently ignored.
    """
    return Settings(
        environment=environment,
        log_level=log_level,
        log_file=log_file,
        debug=debug,
        betterstack_source_token=betterstack_source_token,
        betterstack_ingesting_host=betterstack_ingesting_host,
        RAILWAY_ENVIRONMENT_NAME=railway_environment_name,
        secret_key="a-sufficiently-strong-secret-value-for-tests",
        database_url="postgresql://user:pass@host:5432/db",
        redis_url="redis://localhost:6379/0",
        cloudflare_origin_secret="an-origin-verify-secret-for-tests",
        cors_origins=["https://app.example.com"],
        frontend_base_url="https://app.example.com",
        email_provider="http",
        email_api_key="a-resend-api-key-for-tests",
        migration_database_url="postgresql://migrator:pass@host:5432/db",
        turnstile_enabled=True,
        turnstile_secret_key="a-turnstile-secret-for-tests",
        turnstile_hostnames=["app.example.com"],
    )


def _make_record(name="api.test", level=logging.INFO, msg="hello", args=(), exc_info=None):
    """Build a minimal LogRecord for formatter tests."""
    return logging.LogRecord(
        name=name,
        level=level,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=args,
        exc_info=exc_info,
    )


class TestJsonLogFormatter:
    """Tests for the JSON log formatter."""

    def test_formats_record_as_valid_json(self):
        """
        GIVEN a basic log record
        WHEN JsonLogFormatter formats it
        THEN the output parses as JSON carrying level, logger and message
        """
        # GIVEN
        formatter = JsonLogFormatter()
        record = _make_record(name="api.request", level=logging.INFO, msg="request handled")

        # WHEN
        output = formatter.format(record)

        # THEN
        parsed = json.loads(output)
        assert parsed["level"] == "INFO"
        assert parsed["logger"] == "api.request"
        assert parsed["message"] == "request handled"

    def test_includes_extra_context_fields(self):
        """
        GIVEN a record carrying extra context attributes
        WHEN JsonLogFormatter formats it
        THEN those attributes appear as top-level JSON fields
        """
        # GIVEN
        formatter = JsonLogFormatter()
        record = _make_record(msg="login failed")
        record.request_id = "abc-123"
        record.event = "login_failure"

        # WHEN
        parsed = json.loads(formatter.format(record))

        # THEN
        assert parsed["request_id"] == "abc-123"
        assert parsed["event"] == "login_failure"

    def test_keeps_a_list_of_dicts_as_nested_json(self):
        """
        GIVEN a record whose extra field is a list of dicts, as the assistant turn's sources are
        WHEN JsonLogFormatter formats it
        THEN the field is a JSON array of objects, not a string
        """
        # GIVEN
        formatter = JsonLogFormatter()
        record = _make_record(msg="turn answered")
        entries = [{"n": 1, "title": "Method", "cited": True}, {"n": 2, "title": "Other"}]
        record.sources = entries

        # WHEN
        parsed = json.loads(formatter.format(record))

        # THEN
        assert parsed["sources"] == entries

    def test_includes_timestamp(self):
        """
        GIVEN a basic log record
        WHEN JsonLogFormatter formats it
        THEN a non-empty timestamp field is present
        """
        # GIVEN
        formatter = JsonLogFormatter()
        record = _make_record()

        # WHEN
        parsed = json.loads(formatter.format(record))

        # THEN
        assert parsed["timestamp"]

    def test_serialises_exception_traceback(self):
        """
        GIVEN a record created from an active exception
        WHEN JsonLogFormatter formats it
        THEN the traceback is included under an exception field, naming the type and not the
            message
        """
        # GIVEN
        formatter = JsonLogFormatter()
        try:
            raise ValueError("boom")
        except ValueError:
            import sys

            record = _make_record(msg="unhandled", level=logging.ERROR, exc_info=sys.exc_info())

        # WHEN
        parsed = json.loads(formatter.format(record))

        # THEN
        assert parsed["exception"].splitlines()[-1] == "ValueError"
        assert "ValueError: boom" not in parsed["exception"]


class _PlainHandler(logging.Handler):
    """Stands in for ``LogtailHandler``, which would start a network thread."""

    def __init__(self, source_token: str, host: str) -> None:
        super().__init__()

    def emit(self, record: logging.LogRecord) -> None:
        pass


def _database_error_record() -> logging.LogRecord:
    """Build an ERROR record whose traceback holds a unique violation that quotes a value."""
    wrapped, orig = psycopg2_unique_violation()
    return _make_record(
        name="api.test",
        level=logging.ERROR,
        msg="Unhandled exception",
        exc_info=raised(wrapped, orig),
    )


def _plain_error_record(text: str) -> logging.LogRecord:
    """Build an ERROR record whose exception is not a database error and holds ``text``."""
    import sys

    try:
        raise KeyError(text)
    except KeyError:
        return _make_record(
            name="api.test", level=logging.ERROR, msg="Unhandled exception", exc_info=sys.exc_info()
        )


class TestDatabaseErrorTextInLogs:
    """Every handler this module builds prints database errors without the quoted values."""

    @staticmethod
    def _assert_reduced(output: str) -> None:
        assert SENTINEL not in output
        assert "DETAIL" not in output
        assert "INSERT INTO" not in output
        assert "UniqueViolation" in output

    def test_json_formatter_reduces_the_exception_field(self):
        """
        GIVEN a record whose traceback holds a unique violation that quotes a value
        WHEN JsonLogFormatter formats it
        THEN the exception field still names the error and holds no value, DETAIL or statement
        """
        # GIVEN
        record = _database_error_record()

        # WHEN
        parsed = json.loads(JsonLogFormatter().format(record))

        # THEN
        self._assert_reduced(parsed["exception"])
        assert parsed["message"] == "Unhandled exception"

    def test_local_text_formatter_reduces_the_traceback(self):
        """
        GIVEN the development profile on a laptop
        WHEN its stream handler formats a record with a unique violation
        THEN the traceback in the line holds no value, DETAIL or statement
        """
        # GIVEN
        setup_logging(_settings(environment=Environment.DEV))
        handler = logging.getLogger("api").handlers[0]

        # WHEN
        output = handler.format(_database_error_record())

        # THEN
        self._assert_reduced(output)
        assert "Unhandled exception" in output

    def test_better_stack_handler_ships_a_reduced_message(self):
        """
        GIVEN Better Stack settings and a handler that stands in for the real one
        WHEN the handler formats a record with a unique violation
        THEN the shipped text keeps the message and holds no value, DETAIL or statement
        """
        # GIVEN
        settings = _settings(
            betterstack_source_token="tok",
            betterstack_ingesting_host="s1.example.betterstackdata.com",
        )
        with patch("api.logging_config.LogtailHandler", _PlainHandler):
            setup_logging(settings)
        handler = next(h for h in logging.getLogger("api").handlers if isinstance(h, _PlainHandler))

        # WHEN
        output = handler.format(_database_error_record())

        # THEN
        self._assert_reduced(output)
        assert output.startswith("Unhandled exception")

    def test_last_resort_handler_prints_a_reduced_traceback(self, monkeypatch):
        """
        GIVEN setup_logging has run
        WHEN the last-resort handler formats a record with a unique violation
        THEN the traceback holds no value, DETAIL or statement
        """
        # GIVEN
        last_resort = logging.lastResort
        assert last_resort is not None
        monkeypatch.setattr(last_resort, "formatter", None)
        setup_logging(_settings())

        # WHEN
        output = last_resort.format(_database_error_record())

        # THEN
        self._assert_reduced(output)

    def test_better_stack_handler_ships_a_non_database_error_by_its_class(self):
        """
        GIVEN Better Stack settings and a handler that stands in for the real one
        WHEN the handler formats a record whose exception holds a text
        THEN the shipped text names the class and not the text
        """
        # GIVEN
        import uuid

        text = f"secret-{uuid.uuid4().hex}"
        settings = _settings(
            betterstack_source_token="tok",
            betterstack_ingesting_host="s1.example.betterstackdata.com",
        )
        with patch("api.logging_config.LogtailHandler", _PlainHandler):
            setup_logging(settings)
        handler = next(h for h in logging.getLogger("api").handlers if isinstance(h, _PlainHandler))

        # WHEN
        output = handler.format(_plain_error_record(text))

        # THEN
        assert text not in output
        assert output.splitlines()[-1] == "KeyError"

    def test_last_resort_handler_prints_a_non_database_error_by_its_class(self, monkeypatch):
        """
        GIVEN setup_logging has run
        WHEN the last-resort handler formats a record whose exception holds a text
        THEN the traceback names the class and not the text
        """
        # GIVEN
        import uuid

        text = f"secret-{uuid.uuid4().hex}"
        last_resort = logging.lastResort
        assert last_resort is not None
        monkeypatch.setattr(last_resort, "formatter", None)
        setup_logging(_settings())

        # WHEN
        output = last_resort.format(_plain_error_record(text))

        # THEN
        assert text not in output
        assert output.splitlines()[-1] == "KeyError"

    @pytest.mark.parametrize("formatter", [JsonLogFormatter(), SafeTextFormatter()])
    def test_traceback_text_without_an_exception_is_not_written(self, formatter):
        """
        GIVEN a record that carries traceback text but no exception, as a socket handler's
            receiver builds it
        WHEN the text or the JSON formatter writes it
        THEN the text is not in the output
        """
        # GIVEN
        import uuid

        text = f"secret-{uuid.uuid4().hex}"
        record = _make_record(name="api.test", level=logging.ERROR, msg="Unhandled exception")
        record.exc_text = f"KeyError: {text}"

        # WHEN
        output = formatter.format(record)

        # THEN
        assert text not in output

    def test_cached_traceback_on_the_record_is_the_reduced_one(self):
        """
        GIVEN a record formatted by the safe text formatter
        WHEN the traceback the base class cached on the record is read
        THEN it holds no value, DETAIL or statement
        """
        # GIVEN
        record = _database_error_record()

        # WHEN
        SafeTextFormatter().format(record)

        # THEN
        assert record.exc_text is not None
        self._assert_reduced(record.exc_text)

    @pytest.mark.parametrize("formatter", [JsonLogFormatter(), SafeTextFormatter()])
    def test_failed_connection_logs_its_reason_and_no_name(self, formatter):
        """
        GIVEN a record whose traceback holds a refused connection that names a host, an address
            and a port
        WHEN the JSON formatter and the text formatter format it
        THEN the output holds the reason label
        AND no host, address, port, user or database name
        """
        exc_info = raised(*psycopg2_connection_refused())
        record = _make_record(
            name="api.test", level=logging.ERROR, msg="Unhandled exception", exc_info=exc_info
        )

        output = formatter.format(record)

        assert "(connection failure: refused)" in output
        assert not [name for name in CONNECT_NAMES if name in output]


class TestSetupLogging:
    """Tests for setup_logging."""

    def test_configures_api_logger_with_handler(self):
        """
        GIVEN application settings
        WHEN setup_logging runs
        THEN the 'api' logger gains at least one handler
        """
        # GIVEN
        settings = _settings()

        # WHEN
        setup_logging(settings)

        # THEN
        assert logging.getLogger("api").handlers

    def test_sets_level_from_settings(self):
        """
        GIVEN settings with log_level WARNING
        WHEN setup_logging runs
        THEN the 'api' logger level is WARNING
        """
        # GIVEN
        settings = _settings(log_level="WARNING")

        # WHEN
        setup_logging(settings)

        # THEN
        assert logging.getLogger("api").level == logging.WARNING

    def test_disables_propagation(self):
        """
        GIVEN application settings
        WHEN setup_logging runs
        THEN the 'api' logger does not propagate to the root logger
        """
        # GIVEN
        settings = _settings()

        # WHEN
        setup_logging(settings)

        # THEN
        assert logging.getLogger("api").propagate is False

    def test_uses_json_formatter_outside_development(self):
        """
        GIVEN the production profile
        WHEN setup_logging runs
        THEN the stream handler uses the JSON formatter
        """
        # GIVEN
        settings = _settings(environment=Environment.PROD)

        # WHEN
        setup_logging(settings)

        # THEN
        handler = logging.getLogger("api").handlers[0]
        assert isinstance(handler.formatter, JsonLogFormatter)

    def test_uses_text_formatter_in_development(self):
        """
        GIVEN the development profile on a laptop (no Railway marker)
        WHEN setup_logging runs
        THEN the stream handler uses a plain text formatter
        """
        # GIVEN
        settings = _settings(environment=Environment.DEV)

        # WHEN
        setup_logging(settings)

        # THEN
        handler = logging.getLogger("api").handlers[0]
        assert not isinstance(handler.formatter, JsonLogFormatter)

    def test_uses_json_formatter_on_a_deployed_dev_service(self):
        """
        GIVEN the dev profile running on Railway
        WHEN setup_logging runs
        THEN the stream handler still uses the JSON formatter

        The dev service is a deploy that happens to run the dev profile. Emitting text
        there would leave every ``extra`` field unindexable in the log drain.
        """
        # GIVEN
        settings = _settings(environment=Environment.DEV, railway_environment_name="dev")

        # WHEN
        setup_logging(settings)

        # THEN
        handler = logging.getLogger("api").handlers[0]
        assert isinstance(handler.formatter, JsonLogFormatter)

    def test_repeated_calls_do_not_stack_handlers(self):
        """
        GIVEN setup_logging has already run
        WHEN it runs again with the same settings
        THEN the handler count stays the same
        """
        # GIVEN
        settings = _settings()
        setup_logging(settings)
        first_count = len(logging.getLogger("api").handlers)

        # WHEN
        setup_logging(settings)

        # THEN
        assert len(logging.getLogger("api").handlers) == first_count

    def test_attaches_context_filter_to_handlers(self):
        """
        GIVEN application settings
        WHEN setup_logging runs
        THEN the stream handler carries a ContextFilter
        """
        # GIVEN
        settings = _settings()

        # WHEN
        setup_logging(settings)

        # THEN
        handler = logging.getLogger("api").handlers[0]
        assert any(isinstance(log_filter, ContextFilter) for log_filter in handler.filters)

    def test_adds_rotating_file_handler_when_log_file_set(self, tmp_path):
        """
        GIVEN settings with a log_file path
        WHEN setup_logging runs
        THEN a RotatingFileHandler is attached alongside the stream handler
        """
        # GIVEN
        settings = _settings(log_file=str(tmp_path / "api.log"))

        # WHEN
        setup_logging(settings)

        # THEN
        handlers = logging.getLogger("api").handlers
        assert any(isinstance(handler, RotatingFileHandler) for handler in handlers)

    def test_child_logger_inherits_level(self):
        """
        GIVEN setup_logging configured the parent 'api' logger
        WHEN the effective level of the child 'api.security' logger is read
        THEN it matches the configured parent level
        """
        # GIVEN
        settings = _settings(log_level="WARNING")

        # WHEN
        setup_logging(settings)

        # THEN
        assert logging.getLogger("api.security").getEffectiveLevel() == logging.WARNING

    def test_adds_betterstack_handler_when_configured(self):
        """
        GIVEN settings with both Better Stack fields set
        WHEN setup_logging runs
        THEN a LogtailHandler is attached to the 'api' logger
        """
        # GIVEN
        from unittest.mock import patch

        settings = _settings(
            betterstack_source_token="tok",
            betterstack_ingesting_host="s1.example.betterstackdata.com",
        )

        # WHEN
        with patch("api.logging_config.LogtailHandler") as mock_handler:
            setup_logging(settings)

        # THEN
        mock_handler.assert_called_once()
        assert mock_handler.return_value in logging.getLogger("api").handlers

    def test_normalizes_betterstack_host_with_scheme(self):
        """
        GIVEN a Better Stack host copied as a full https URL with a trailing slash
        WHEN setup_logging runs
        THEN LogtailHandler receives a single-scheme, bare host
        """
        # GIVEN
        from unittest.mock import patch

        settings = _settings(
            betterstack_source_token="tok",
            betterstack_ingesting_host="https://s1.example.betterstackdata.com/",
        )

        # WHEN
        with patch("api.logging_config.LogtailHandler") as mock_handler:
            setup_logging(settings)

        # THEN
        assert mock_handler.call_args.kwargs["host"] == "https://s1.example.betterstackdata.com"

    def test_skips_betterstack_handler_when_unconfigured(self):
        """
        GIVEN settings without Better Stack fields
        WHEN setup_logging runs
        THEN no LogtailHandler is created
        """
        # GIVEN
        from unittest.mock import patch

        settings = _settings()

        # WHEN
        with patch("api.logging_config.LogtailHandler") as mock_handler:
            setup_logging(settings)

        # THEN
        mock_handler.assert_not_called()


class TestExternalLoggers:
    """Tests for the third-party loggers wired into the same handlers."""

    def test_every_external_logger_shares_the_api_handlers(self):
        """
        GIVEN application settings
        WHEN setup_logging runs
        THEN each external logger carries the very same handler objects as 'api'

        Sharing the objects, not just the types, is what keeps the Better Stack
        handler a single HTTP client with a single buffer instead of one per logger.
        """
        # GIVEN
        settings = _settings(
            betterstack_source_token="a-source-token",
            betterstack_ingesting_host="in.example.com",
        )

        # WHEN
        setup_logging(settings)

        # THEN
        api_handlers = logging.getLogger("api").handlers
        for name in _EXTERNAL_LOG_LEVELS:
            assert logging.getLogger(name).handlers == api_handlers

    def test_every_external_logger_stops_propagating(self):
        """
        GIVEN application settings
        WHEN setup_logging runs
        THEN each external logger has propagation disabled

        They already carry the full handler set, so propagation would emit each
        record a second time through an ancestor.
        """
        # GIVEN
        settings = _settings()

        # WHEN
        setup_logging(settings)

        # THEN
        for name in _EXTERNAL_LOG_LEVELS:
            assert logging.getLogger(name).propagate is False

    def test_external_levels_match_the_mapping(self):
        """
        GIVEN application settings
        WHEN setup_logging runs
        THEN each external logger sits at its pinned level
        """
        # GIVEN
        settings = _settings()

        # WHEN
        setup_logging(settings)

        # THEN
        for name, level in _EXTERNAL_LOG_LEVELS.items():
            assert logging.getLogger(name).level == level

    def test_uvicorn_error_is_kept_at_info(self):
        """
        GIVEN the external logger mapping
        WHEN it is read
        THEN uvicorn.error sits at INFO

        It carries startup, shutdown, and protocol failures: the records that explain
        a boot that never finished. Raising it would hide them from the drain.
        """
        # GIVEN/WHEN / THEN
        assert _EXTERNAL_LOG_LEVELS["uvicorn.error"] == logging.INFO

    def test_sqlalchemy_stays_above_debug_even_when_log_level_is_debug(self):
        """
        GIVEN settings asking for DEBUG everywhere
        WHEN setup_logging runs
        THEN sqlalchemy.engine is still pinned at WARNING

        Regression guard for a PII leak, not a style preference: sqlalchemy.engine's
        DEBUG level prints bound query parameters, meaning password hashes, raw
        addresses, and reset-token hashes, and the dev deploy runs at DEBUG against a
        real database.
        """
        # GIVEN
        settings = _settings(log_level="DEBUG")

        # WHEN
        setup_logging(settings)

        # THEN
        assert logging.getLogger("api").level == logging.DEBUG
        assert logging.getLogger("sqlalchemy.engine").level == logging.WARNING

    @pytest.mark.parametrize("name", ["httpx", "httpx2", "urllib3", "botocore"])
    def test_url_carrying_client_loggers_stay_at_warning_when_log_level_is_debug(self, name):
        """
        GIVEN settings asking for DEBUG everywhere
        WHEN setup_logging runs
        THEN the logger of each HTTP client that logs a request's address is pinned at WARNING

        Regression guard for a leak of request addresses: the INFO records of these clients
        carry the full URL of an outgoing request, query string, fragment and credentials
        included (httpx and httpx2 log every request, urllib3 a redirect with its target and
        location). They would reach the log drain, and as Sentry breadcrumbs the error
        tracker, which the filter of the request breadcrumb does not cover.
        """
        # GIVEN
        settings = _settings(log_level="DEBUG")

        # WHEN
        setup_logging(settings)

        # THEN
        assert logging.getLogger(name).level == logging.WARNING

    def test_repeated_calls_do_not_stack_external_handlers(self):
        """
        GIVEN setup_logging has already run
        WHEN it runs again
        THEN the external loggers' handler counts stay the same
        """
        # GIVEN
        settings = _settings()
        setup_logging(settings)
        before = {name: len(logging.getLogger(name).handlers) for name in _EXTERNAL_LOG_LEVELS}

        # WHEN
        setup_logging(settings)

        # THEN
        after = {name: len(logging.getLogger(name).handlers) for name in _EXTERNAL_LOG_LEVELS}
        assert after == before


class TestCreateAppLogging:
    """Tests that the application factory wires logging."""

    def test_create_app_invokes_setup_logging(self):
        """
        GIVEN the application factory
        WHEN create_app runs
        THEN setup_logging is invoked once
        """
        # GIVEN
        from unittest.mock import patch

        from api.main import create_app

        # WHEN/THEN
        with patch("api.main.setup_logging") as mock_setup:
            create_app()

        mock_setup.assert_called_once()


class TestSentryInit:
    """Tests for the Sentry initialisation guard."""

    def test_initializes_when_dsn_set(self):
        """
        GIVEN settings carrying a Sentry DSN
        WHEN _init_sentry runs
        THEN sentry_sdk.init is called once with the user data of the SDK switched off
        """
        # GIVEN
        from unittest.mock import MagicMock, patch

        from api.main import _init_sentry

        settings = MagicMock()
        settings.sentry_dsn = "https://key@o0.ingest.sentry.io/1"
        settings.environment = Environment.PROD

        # WHEN/THEN
        with patch("api.main.sentry_sdk.init") as mock_init:
            _init_sentry(settings)

        mock_init.assert_called_once()
        assert mock_init.call_args.kwargs["data_collection"]["user_info"] is False

    def test_skipped_when_dsn_absent(self):
        """
        GIVEN settings without a Sentry DSN
        WHEN _init_sentry runs
        THEN sentry_sdk.init is not called
        """
        # GIVEN
        from unittest.mock import MagicMock, patch

        from api.main import _init_sentry

        settings = MagicMock()
        settings.sentry_dsn = None

        # WHEN/THEN
        with patch("api.main.sentry_sdk.init") as mock_init:
            _init_sentry(settings)

        mock_init.assert_not_called()


class TestLifespanLogging:
    """Tests that the lifespan logs application start and stop."""

    @staticmethod
    def _run_lifespan():
        """Start and stop the app under TestClient, returning the captured logger mock."""
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        from api.main import create_app

        with (
            patch("api.main.create_db_and_tables"),
            patch("api.main.logger") as mock_logger,
        ):
            app = create_app()
            with TestClient(app):
                pass
        return mock_logger

    @staticmethod
    def _events(mock_logger):
        """Collect the ``event`` field from every info call carrying an extra mapping."""
        return [
            call.kwargs["extra"]["event"]
            for call in mock_logger.info.call_args_list
            if "extra" in call.kwargs
        ]

    @staticmethod
    def _record_for(mock_logger, event):
        """Return the extra mapping of the info call matching the given event."""
        for call in mock_logger.info.call_args_list:
            extra = call.kwargs.get("extra", {})
            if extra.get("event") == event:
                return extra
        raise AssertionError(f"No info log with event={event!r}")

    def test_logs_startup_event_with_version_and_environment(self):
        """
        GIVEN the application factory
        WHEN the app starts under lifespan
        THEN an app_startup record carries the api_version and environment
        """
        # WHEN
        mock_logger = self._run_lifespan()

        # THEN
        assert "app_startup" in self._events(mock_logger)
        extra = self._record_for(mock_logger, "app_startup")
        assert extra["api_version"]
        assert extra["environment"]

    def test_logs_shutdown_event(self):
        """
        GIVEN the application factory
        WHEN the app stops after lifespan
        THEN an app_shutdown record is emitted
        """
        # WHEN
        mock_logger = self._run_lifespan()

        # THEN
        assert "app_shutdown" in self._events(mock_logger)


@pytest.fixture(autouse=True)
def restore_root_logger():
    """Take the last-resort handler off the root logger when ``setup_logging`` put it there."""
    root, last_resort = logging.getLogger(), logging.lastResort
    was_on_root = last_resort in root.handlers
    yield
    if last_resort is not None and not was_on_root:
        root.removeHandler(last_resort)
