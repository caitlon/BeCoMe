"""Tests of what a failed start, a failed stop, a lost thread and the end of the process write.

Each test runs the application in a process of its own, because what it checks happens past the
last ``try``: uvicorn's exit code, the interpreter's exception hook and the output of both. The
child gets a bare environment and a working directory without a ``.env``, Sentry sends to a file,
and uvicorn listens on a free loopback port.
"""

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from tests.guards import network_guard
from tests.shared.sentry_capture import FAKE_DSN

_REPO_ROOT = Path(__file__).resolve().parents[3]

# Runs the application under uvicorn's own ``run`` with one planted failure. Records are written
# by both formatters: the text one of the profile to stderr, the JSON one to stdout.
_SERVE = """
import logging, os, sys, threading
import sentry_sdk
import uvicorn
from sentry_sdk.transport import Transport

from tests.guards import network_guard

network_guard.install()

# Not in the arguments: the SDK sends those with every event.
mode, marker, sent = (os.environ[name] for name in ("MODE", "MARKER", "SENT"))


class ToFile(Transport):
    def capture_envelope(self, envelope):
        with open(sent, "ab") as out:
            for item in envelope.items:
                out.write(item.get_bytes().replace(b"\\n", b" ") + b"\\n")


real_init = sentry_sdk.init
sentry_sdk.init = lambda **kwargs: real_init(**kwargs, transport=ToFile())

import api.main
from api.observability.logging_config import JsonLogFormatter

to_stdout = logging.StreamHandler(sys.stdout)
to_stdout.setFormatter(JsonLogFormatter())
for name in ("api", "uvicorn.error"):
    logging.getLogger(name).addHandler(to_stdout)


def fail(*args, **kwargs):
    raise RuntimeError(marker)


class Finalised:
    def __del__(self):
        fail()

    def __repr__(self):
        return marker


# Lets a thread or a finaliser fail when the mode asks for one at this moment.
def lose(when):
    if mode == f"thread {when}":
        thread = threading.Thread(target=fail, name=marker)
        thread.start()
        thread.join()
    if mode == f"finaliser {when}":
        Finalised()


async def main_loop(self):
    lose("inside")
    if mode == "serving":
        fail()


uvicorn.Server.main_loop = main_loop
api.main.warm_up_connection_pool = lambda: None
api.main.create_db_and_tables = fail if mode == "startup" else lambda: None
if mode == "shutdown":
    real_info = api.main.logger.info
    api.main.logger.info = lambda message, **kwargs: (
        fail() if message == "Application stopped" else real_info(message, **kwargs)
    )
# log_config=None keeps the handlers setup_logging attached at import.
lose("before")
uvicorn.run(api.main.app, host="127.0.0.1", port=0, log_config=None)
lose("after")
if mode == "finaliser at exit":
    # Lives until the interpreter empties this module, which starts with the names in "_", so
    # the finaliser still finds the function it calls.
    _kept = Finalised()
"""


# Imports the application, which is where the settings are read.
_IMPORT = """
from tests.guards import network_guard

network_guard.install()

import api.main
"""

# The same, with a thread and a finaliser that fail while the application is imported.
_LOSE_AT_IMPORT = (
    """
import os, sys, threading


def fail(*args):
    raise RuntimeError(os.environ["MARKER"])


class Finalised:
    __del__ = fail


class FailOnTheWay:
    def find_spec(self, name, path=None, target=None):
        if name == "api.db.engine":
            thread = threading.Thread(target=fail)
            thread.start()
            thread.join()
            Finalised()


sys.meta_path.insert(0, FailOnTheWay())
"""
    + _IMPORT
)


class _Ended(NamedTuple):
    """How a child process ended and everything it wrote."""

    code: int
    err: str
    out: str
    events: list[dict[str, Any]]
    sent: str


def _run(tmp_path: Path, program: str, **env: str) -> _Ended:
    """Run a program in a process of its own and collect what it wrote."""
    refused = tmp_path / "refused.jsonl"
    sent = tmp_path / "sent"
    sent.touch()
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell; sys.executable is trusted
        [sys.executable, "-c", program],
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "PYTHONPATH": str(_REPO_ROOT),
            "SECRET_KEY": uuid.uuid4().hex,
            "SENTRY_AGENT_HINTS": "0",
            "SENT": str(sent),
            "TESTING": "1",
            network_guard.LOG_ENV: str(refused),
            **env,
        },
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert not refused.exists(), refused.read_text()
    text = sent.read_text()
    payloads = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
    # An event has a level and an id; a session or a client report has not both.
    events = [item for item in payloads if "event_id" in item and "level" in item]
    return _Ended(result.returncode, result.stderr, result.stdout, events, text)


def _marker() -> str:
    return f"sentinel-{uuid.uuid4().hex}"


class TestFailureUnderUvicorn:
    """A failure of the server's life is reported once, by type, and uvicorn exits as before."""

    @pytest.mark.parametrize(
        ("mode", "code", "says", "mechanism", "logged"),
        [
            ("startup", 3, "Application startup failed. Exiting.", "logging", "app_startup_failed"),
            (
                "shutdown",
                0,
                "Application shutdown failed. Exiting.",
                "logging",
                "app_shutdown_failed",
            ),
            ("serving", 1, "RuntimeError", "excepthook", "process_exception"),
        ],
    )
    def test_the_failure_is_one_event_and_its_text_is_nowhere(
        self, tmp_path, mode, code, says, mechanism, logged
    ):
        """
        GIVEN the application under uvicorn, with Sentry on
        WHEN its start, its stop or the server itself raises an exception that holds a marker
        THEN the exit code and the closing line are uvicorn's and the interpreter's own
        AND one record names the failure, with the frame that raised it
        AND Sentry gets one event, with the exception type and an empty value
        AND the marker is not on stderr, not in the JSON records and in nothing Sentry gets
        """
        marker = _marker()

        ended = _run(tmp_path, _SERVE, MODE=mode, MARKER=marker, SENTRY_DSN=FAKE_DSN)

        assert ended.code == code, ended.err
        assert f"{says}\n" in ended.err
        records = [json.loads(line) for line in ended.out.splitlines()]
        (record,) = [item for item in records if item.get("event") == logged]
        assert record["exception_type"] == "RuntimeError"
        assert "in fail" in record["exception"]
        (event,) = ended.events
        (value,) = event["exception"]["values"]
        assert (value["type"], value["value"]) == ("RuntimeError", "")
        assert value["mechanism"]["type"] == mechanism
        for written in (ended.err, ended.out, ended.sent):
            assert marker not in written


class TestLostFailure:
    """A failure in a thread or a finaliser is reported once, by type, at any time."""

    @pytest.mark.parametrize("when", ["before", "inside", "after"])
    @pytest.mark.parametrize(
        ("source", "mechanism", "logged"),
        [
            ("thread", "threading", "thread_exception"),
            ("finaliser", "unraisablehook", "unraisable_exception"),
        ],
    )
    def test_it_is_one_event_and_its_text_is_nowhere(
        self, tmp_path, source, mechanism, logged, when
    ):
        """
        GIVEN the application under uvicorn, with Sentry on and its debug output asked for in the
              environment, which would print each repeated event with the exception's text
        WHEN a thread or a finaliser raises before the lifespan starts, inside it or after it ends
        THEN the server ends as it would without the failure
        AND one record names the failure, with the frame that raised it
        AND Sentry gets one event, with the exception type and an empty value
        AND the marker is not on stderr, not in the JSON records and in nothing Sentry gets
        """
        marker = _marker()

        ended = _run(
            tmp_path,
            _SERVE,
            MODE=f"{source} {when}",
            MARKER=marker,
            SENTRY_DSN=FAKE_DSN,
            SENTRY_DEBUG="1",
        )

        assert ended.code == 0, ended.err
        records = [json.loads(line) for line in ended.out.splitlines()]
        (record,) = [item for item in records if item.get("event") == logged]
        assert record["exception_type"] == "RuntimeError"
        assert "in fail" in record["exception"]
        assert "in fail\n" in ended.err
        (event,) = ended.events
        (value,) = event["exception"]["values"]
        assert (value["type"], value["value"]) == ("RuntimeError", "")
        assert value["mechanism"]["type"] == mechanism
        for written in (ended.err, ended.out, ended.sent):
            assert marker not in written

    def test_a_finaliser_that_runs_at_interpreter_exit_names_its_type_only(self, tmp_path):
        """
        GIVEN the application stopped, and an object that lives until its module is emptied
        WHEN its finaliser raises, after logging and Sentry have shut down
        THEN one line on stderr has the exception type and the place, without the marker
        """
        marker = _marker()

        ended = _run(tmp_path, _SERVE, MODE="finaliser at exit", MARKER=marker, SENTRY_DSN=FAKE_DSN)

        assert ended.code == 0, ended.err
        last = ended.err.splitlines()[-1]
        assert last.startswith("Unraisable exception at interpreter exit: RuntimeError at ")
        for written in (ended.err, ended.out, ended.sent):
            assert marker not in written


class TestFailureAtImport:
    """An exception raised while the application is imported prints no value it was given."""

    def test_a_lost_thread_and_a_finaliser_are_named_without_their_text(self, tmp_path):
        """
        GIVEN a thread and a finaliser that raise while the application imports its modules
        WHEN the import goes on to its end
        THEN stderr names both failures, without the marker
        """
        marker = _marker()

        ended = _run(tmp_path, _LOSE_AT_IMPORT, MARKER=marker)

        assert ended.code == 0, ended.err
        assert "Unhandled exception in a thread\n" in ended.err
        assert "Unraisable exception\n" in ended.err
        assert ended.err.count("\nRuntimeError\n") == 2
        assert marker not in ended.err

    def test_a_storage_address_stays_out_of_stderr(self, tmp_path):
        """
        GIVEN a Redis address with a scheme the rate limiter does not know
        WHEN the application is imported, which opens the limiter's storage
        THEN the process ends with the exception's type and no part of the address
        """
        marker = _marker()

        ended = _run(tmp_path, _IMPORT, REDIS_URL=f"unknown://user:{marker}@host/0")

        assert ended.code == 1
        assert "Unhandled exception ended the process" in ended.err
        assert ended.err.rstrip().endswith("limits.errors.ConfigurationError")
        assert marker not in ended.err

    @pytest.mark.parametrize(
        ("variable", "named"),
        [
            ("ACCESS_TOKEN_EXPIRE_MINUTES", "access_token_expire_minutes"),
            ("CORS_ORIGINS", 'error parsing value for field "cors_origins"'),
            ("APP_ENV", "APP_ENV must be one of dev, test, prod"),
            ("ENVIRONMENT", "Select the profile with APP_ENV, not ENVIRONMENT"),
        ],
    )
    def test_a_refused_setting_is_named_without_its_value(self, tmp_path, variable, named):
        """
        GIVEN a setting whose value cannot be read
        WHEN the application is imported
        THEN stderr names the setting, so an operator can correct it, and not the value
        """
        marker = _marker()

        ended = _run(tmp_path, _IMPORT, **{variable: marker})

        assert ended.code == 1
        assert named in ended.err
        assert marker not in ended.err

    def test_a_refused_deploy_names_the_rule_without_the_settings(self, tmp_path):
        """
        GIVEN a production profile with a secret key that is too short
        WHEN the application is imported
        THEN stderr says what the key must be and holds no part of it
        """
        ended = _run(tmp_path, _IMPORT, APP_ENV="prod", SECRET_KEY="short-key")

        assert ended.code == 1
        assert "secret_key must be a strong non-default value" in ended.err
        assert "short-key" not in ended.err
