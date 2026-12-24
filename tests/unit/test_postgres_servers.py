"""Tests for the clean-up after killed test processes, with a stand-in for each server.

A stand-in is a sleeping program whose command line names a data folder the way a PostgreSQL
server's does. Real servers would take shared memory segments, of which macOS has 32.
"""

import fcntl
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from tests.shared import postgres_servers
from tests.shared.postgres_servers import (
    OWNER_LOCK,
    prepare_for_server,
    running_servers,
    stop_servers_of_dead_runs,
)

_ROOT = Path(__file__).resolve().parents[2]
# The line it prints says that Python has started. A SIGINT that comes earlier can be swallowed.
_SLEEP = "import time; print(flush=True); time.sleep(600)"
_IGNORES_SIGINT = "import signal; signal.signal(signal.SIGINT, signal.SIG_IGN); "
# A test run in the background starts with SIGINT ignored, and its children inherit that.
_TAKES_SIGINT = "import signal; signal.signal(signal.SIGINT, signal.SIG_DFL); "

# A test process: takes the lock, starts a server in a session of its own, waits until it is ready,
# prints its pid and sleeps.
_TEST_PROCESS = """
import signal, subprocess, sys, time
from pathlib import Path
from tests.shared.postgres_servers import hold_owner_lock

base_temp, data, program = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
hold_owner_lock(base_temp)
# PostgreSQL takes SIGINT also when the test process was started with the signal ignored.
signal.signal(signal.SIGINT, signal.SIG_DFL)
server = subprocess.Popen(
    [sys.executable, "-c", program, "-D", data, "-F"],
    stdout=subprocess.PIPE,
    start_new_session=True,
)
server.stdout.readline()
Path(data, "postmaster.pid").write_text(f"{server.pid}\\n{data}\\n")
print(server.pid, flush=True)
time.sleep(600)
"""


class _Run:
    """One test process with one server."""

    def __init__(self, base_temp: Path, program: str) -> None:
        self.data = base_temp.resolve() / "pytest-postgresql-server0" / "data-5000"
        self.data.mkdir(parents=True)
        self.process = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            [sys.executable, "-c", _TEST_PROCESS, base_temp, self.data, program],
            stdout=subprocess.PIPE,
            text=True,
            cwd=_ROOT,
        )
        assert self.process.stdout is not None
        self.server_pid = int(self.process.stdout.readline())

    def kill(self) -> None:
        """End the test process the way no handler and no teardown sees."""
        self.process.kill()
        self.process.wait()

    @property
    def server_runs(self) -> bool:
        """Whether the server is still there."""
        return self.server_pid in running_servers(self.data.parents[1])


@pytest.fixture
def start_run(tmp_path: Path) -> Iterator[Callable[..., _Run]]:
    """Start test processes under ``tmp_path`` and end what is left of them."""
    runs: list[_Run] = []

    def start(folder: str, program: str = _SLEEP) -> _Run:
        runs.append(_Run(tmp_path / folder, program))
        return runs[-1]

    yield start
    for run in runs:
        if run.server_runs:
            os.kill(run.server_pid, signal.SIGKILL)
        run.kill()
        assert run.process.stdout is not None
        run.process.stdout.close()


class TestStopServersOfDeadRuns:
    """A server is stopped when its test process is gone, and only then."""

    @pytest.mark.parametrize("folder", ["pytest-1", "pytest-1/popen-gw0"])
    def test_a_killed_process_loses_its_server_and_a_live_one_keeps_it(
        self, tmp_path, start_run, folder
    ):
        """
        GIVEN two test processes with a server each, one of them killed with SIGKILL
        WHEN the servers of dead runs are stopped
        THEN the server of the killed one is gone and the other one still runs
        """
        # GIVEN
        dead = start_run(folder)
        live = start_run("pytest-2")
        dead.kill()
        assert dead.server_runs, "the server must outlive the killed process"

        # WHEN
        stopped = stop_servers_of_dead_runs(tmp_path)

        # THEN
        assert stopped == [dead.data]
        assert not dead.server_runs
        assert live.server_runs

    def test_a_worker_that_died_loses_its_server_while_its_run_goes_on(self, tmp_path, start_run):
        """
        GIVEN two workers of one run, one of them killed
        WHEN the servers of dead runs are stopped
        THEN only the server of the killed worker is gone
        """
        dead = start_run("pytest-1/popen-gw0")
        live = start_run("pytest-1/popen-gw1")
        dead.kill()

        assert stop_servers_of_dead_runs(tmp_path) == [dead.data]
        assert live.server_runs

    @pytest.mark.parametrize("folder", ["pytest-2", "pytest-2/popen-gw0"])
    def test_a_process_that_prepares_for_a_server_clears_dead_runs_and_takes_its_lock(
        self, tmp_path, start_run, folder
    ):
        """
        GIVEN a dead run with a server
        WHEN this process prepares its own folder for a server
        THEN the server of the dead run is gone, and the folder of this process is locked
        """
        dead = start_run("pytest-1")
        dead.kill()
        own = tmp_path / folder
        own.mkdir(parents=True)

        assert prepare_for_server(own) == [dead.data]
        with (own / OWNER_LOCK).open() as lock, pytest.raises(BlockingIOError):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    @pytest.mark.filterwarnings("error:PostgreSQL server")
    def test_a_process_that_got_the_pid_of_a_server_is_left_alone(self, tmp_path, start_run):
        """
        GIVEN a dead run whose server is gone, and a server of other data that now has its pid
        WHEN the servers of dead runs are stopped
        THEN nothing is stopped, and no warning tells of a server that ignored the request
        """
        dead = start_run("pytest-1")
        dead.kill()
        os.kill(dead.server_pid, signal.SIGKILL)
        program = _TAKES_SIGINT + _SLEEP
        command = [sys.executable, "-c", program, "-D", tmp_path / "other", "-F"]
        with subprocess.Popen(command, stdout=subprocess.PIPE) as other:  # noqa: S603 - fixed argv
            try:
                assert other.stdout is not None
                other.stdout.readline()
                (dead.data / "postmaster.pid").write_text(f"{other.pid}\n")

                assert stop_servers_of_dead_runs(tmp_path) == []
                # A signal would have ended it within this time.
                with pytest.raises(subprocess.TimeoutExpired):
                    other.wait(timeout=0.5)
            finally:
                other.kill()

    def test_a_server_of_a_run_without_a_lock_is_left_alone(self, tmp_path, start_run):
        """
        GIVEN a server whose test process is gone and left no lock file
        WHEN the servers of dead runs are stopped
        THEN the server still runs, because nothing proves that its run is dead
        """
        run = start_run("pytest-1")
        run.kill()
        (tmp_path / "pytest-1" / OWNER_LOCK).unlink()

        assert stop_servers_of_dead_runs(tmp_path) == []
        assert run.server_runs

    @pytest.mark.parametrize("content", ["", "not a pid\n"])
    def test_an_unreadable_pid_file_is_passed_over(self, tmp_path, start_run, content):
        """
        GIVEN two dead runs, the first with a pid file that holds no pid
        WHEN the servers of dead runs are stopped
        THEN the server of the second is stopped
        """
        broken, dead = start_run("pytest-1"), start_run("pytest-2")
        broken.kill()
        dead.kill()
        os.kill(broken.server_pid, signal.SIGKILL)
        (broken.data / "postmaster.pid").write_text(content)

        assert stop_servers_of_dead_runs(tmp_path) == [dead.data]

    def test_a_server_that_does_not_stop_is_reported(self, tmp_path, start_run, monkeypatch):
        """
        GIVEN a server of a dead run that ignores the request to stop
        WHEN the servers of dead runs are stopped
        THEN a warning names it and it does not count as stopped
        """
        run = start_run("pytest-1", _IGNORES_SIGINT + _SLEEP)
        run.kill()
        monkeypatch.setattr(postgres_servers, "_STOP_TIMEOUT_SECONDS", 0.1)

        with pytest.warns(UserWarning, match=f"server {run.server_pid} "):
            assert stop_servers_of_dead_runs(tmp_path) == []
        assert run.server_runs
