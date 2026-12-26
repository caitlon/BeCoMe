"""Root conftest: keeps the whole suite on this machine.

pytest loads this file before any other conftest and before collecting a single test
module, in the controller and in every xdist worker, so nothing here may import ``api``.

Two layers keep it here. The environment in ``tests/test.env`` is pinned first:
``Settings`` reads the repository's ``.env``, which on a developer machine can name a
live mail provider, a tracing key or a model host, and a process variable beats every
dotenv file. Then the socket guard refuses whatever still tries to leave the machine
(``tests/guards/network_guard.py``), and a test that met a refusal fails even when the client
swallowed the error. A refusal swallowed outside any test (a module or session fixture,
its teardown) fails the run when the session ends.

The same way, a record of an ``api`` logger with a field that names a credential or a raw
identifier fails the test that emitted it (``tests/guards/log_field_guard.py``).

``api.main`` replaces the thread and unraisable hooks for the life of its process. pytest warns
about a lost thread and a failing finaliser through the same two hooks, so its own are put back
around every test.

Passwords are hashed at the lowest bcrypt cost (``tests/shared/password_cost.py``), set before
``api`` is imported because some modules hash one at import.

Once the tests are collected, the heap is frozen: the modules and items of the whole suite live
until the run ends, so no garbage collection has to walk them again.
"""

import contextlib
import gc
import logging
import os
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from src.calculators.become_calculator import BeCoMeCalculator
from tests.guards import log_field_guard, network_guard

_TEST_ENV = Path(__file__).with_name("test.env")

# Read by the LangSmith library from the process environment only, never from .env, so
# removing them is enough, and a blank endpoint is not a value the library should see.
_REMOVED = (
    "LANGSMITH_API_KEY",
    "LANGSMITH_ENDPOINT",
    "LANGSMITH_PROJECT",
    "LANGCHAIN_API_KEY",
    "LANGCHAIN_ENDPOINT",
    "LANGCHAIN_PROJECT",
)


def read_test_env() -> dict[str, str]:
    """Parse the ``KEY=VALUE`` lines of the shared test environment.

    :return: Each variable and its value, blank values included.
    """
    values: dict[str, str] = {}
    for line in _TEST_ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            name, _, value = line.partition("=")
            values[name.strip()] = value.strip()
    return values


def _pin_environment() -> None:
    os.environ.update(read_test_env())
    for name in _REMOVED:
        os.environ.pop(name, None)
    os.environ.setdefault("SECRET_KEY", "test-secret-key")
    # An app built in a test keeps the DEBUG records, so the log field guard reads them too.
    os.environ["LOG_LEVEL"] = "DEBUG"
    # A default, not forced: the E2E and DAST runs pass their own local URL. Each is set in
    # the process, so a remote URL in .env never applies.
    os.environ.setdefault("DATABASE_URL", "sqlite://")
    # The database drivers open their sockets in C (libpq), below the socket guard, so the
    # URL and libpq's own variables are checked here. MIGRATION_DATABASE_URL and
    # ASSISTANT_VECTOR_DB_URL are blanked by test.env, so only DATABASE_URL (which the E2E
    # and DAST runs set) can still carry a host.
    remote = network_guard.remote_database_host(os.environ["DATABASE_URL"])
    name = "DATABASE_URL"
    if remote is None and (variable := network_guard.remote_libpq_environment()):
        name, remote = variable
    if remote is not None:
        raise RuntimeError(f"{name} must point at this machine in tests, not {remote!r}")


_pin_environment()
network_guard.install()
log_field_guard.install()
# bcrypt comes with the api extra; the core library's tests run without it.
with contextlib.suppress(ModuleNotFoundError):
    from tests.shared import password_cost

    password_cost.install()

_PYTEST_HOOKS = pytest.StashKey[tuple[Any, Any]]()


@pytest.hookimpl(trylast=True)
def pytest_configure(config: pytest.Config) -> None:
    """Remember the hooks pytest installed, before a test module imports the application.

    :param config: The configuration of the run.
    """
    config.stash[_PYTEST_HOOKS] = (threading.excepthook, sys.unraisablehook)


@pytest.hookimpl(trylast=True)
def pytest_collection_finish() -> None:
    """Take everything the collection of the tests built out of later garbage collections.

    A full collection walks every tracked object. With the whole suite collected that takes a
    tenth of a second or more, and the growth check (``tests/shared/timing.py``) runs one before
    each timed run. What is made after this point is tracked and collected as before.
    """
    gc.collect()
    gc.freeze()


@pytest.fixture(scope="class")
def calculator() -> BeCoMeCalculator:
    """Provide a BeCoMeCalculator instance for tests.

    :return: BeCoMeCalculator instance
    """
    return BeCoMeCalculator()


@pytest.fixture
def no_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Run a test where there is no ``.env``, so ``Settings`` reads none of its values.

    ``Settings`` looks for the file in the working directory. The three paths of the assistant's
    corpus and captions are taken out of the environment too. A module asks for it with
    ``pytest.mark.usefixtures``. It is not on for every test, because some read files of the
    repository by a relative path.
    """
    monkeypatch.chdir(tmp_path)
    for name in (
        "ASSISTANT_PRIVATE_CORPUS_MANIFEST",
        "ASSISTANT_PRIVATE_CORPUS_DIRS",
        "ASSISTANT_CAPTIONS_FILE",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _pytest_hooks_in_place(pytestconfig: pytest.Config) -> Iterator[None]:
    """Give each test pytest's thread and unraisable hooks, and take back what it left.

    :param pytestconfig: The configuration that holds them.
    :yield: Control to the test.
    """
    hooks = pytestconfig.stash[_PYTEST_HOOKS]
    threading.excepthook, sys.unraisablehook = hooks
    yield
    threading.excepthook, sys.unraisablehook = hooks


@pytest.fixture(autouse=True)
def _no_forbidden_log_field() -> Iterator[None]:
    """Fail a test during which an ``api`` record carried a forbidden field name.

    Each test starts with the ``api`` logger at DEBUG, whatever level the one before left. A
    record emitted before the test, by a module or session fixture, counts here too.

    :yield: Control to the test.
    """
    logging.getLogger("api").setLevel(logging.DEBUG)
    yield
    if found := log_field_guard.take_violations():
        pytest.fail(f"forbidden log field(s): {', '.join(found)}", pytrace=False)


@pytest.fixture(autouse=True)
def _no_swallowed_network_attempt(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail a test whose code met a refused socket and swallowed the error.

    An attempt made by another test (a background thread outlives its test) is named
    with the test it was recorded under.

    :param request: The running test.
    :yield: Control to the test.
    """
    seen = len(network_guard.attempts)
    yield
    new = network_guard.attempts[seen:]
    found: set[str] = set()
    for attempt in new:
        owner = attempt["test"].rpartition(" (")[0] or attempt["test"]
        label = f"{attempt['operation']} to {attempt['target']}"
        if owner != request.node.nodeid:
            label += f" (first recorded under {owner})"
        found.add(label)
    for attempt in new:
        attempt["reported"] = True
    if found:
        targets = ", ".join(sorted(found))
        pytest.fail(f"the test tried to leave the machine: {targets}", pytrace=False)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_sessionfinish(session: pytest.Session) -> Iterator[None]:
    """Fail the run when a guard recorded something that no test reported.

    A module or session fixture is set up before the per-test fixture takes its snapshot,
    so a refusal it swallows never reaches ``_no_swallowed_network_attempt``, and a forbidden
    log field of the last teardown reaches no test at all. ``shouldfail`` is what an xdist
    worker sends to the controller: its own exit status is not.

    :param session: The finishing session.
    :yield: Control to the other ``pytest_sessionfinish`` hooks.
    """
    messages = []
    if missed := [a for a in network_guard.attempts if not a.get("reported")]:
        targets = ", ".join(sorted({f"{a['operation']} to {a['target']}" for a in missed}))
        messages.append(f"the run tried to leave the machine outside a test: {targets}")
    if found := log_field_guard.take_violations():
        messages.append(f"forbidden log field(s) outside a test: {', '.join(found)}")
    if messages:
        message = "; ".join(messages)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        session.shouldfail = message
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_line(message, red=True)
    return (yield)
