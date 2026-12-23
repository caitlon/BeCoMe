"""Find and stop the PostgreSQL servers of test processes that were killed.

pytest-postgresql stops its server in the teardown of a fixture, and a killed process never gets
there. So every process that starts a server first locks a file in its base temp folder and holds
the lock until it ends. The kernel drops the lock with the process, however that ends, so a lock
that another process can take proves that its owner is dead. A pid on its own proves nothing: the
system gives it to a new process later.
"""

import fcntl
import os
import signal
import subprocess
import time
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

OWNER_LOCK = "postgres-owner.lock"
_STOP_TIMEOUT_SECONDS = 30.0


def prepare_for_server(base_temp: Path) -> list[Path]:
    """Make this process ready to start a server: lock its folder, then clear dead runs.

    :param base_temp: the base temp folder of this process
    :return: the data folders of the servers that were stopped
    """
    hold_owner_lock(base_temp)
    return stop_servers_of_dead_runs(folder_of_runs(base_temp))


def folder_of_runs(base_temp: Path) -> Path:
    """Return the folder that holds this run and the others.

    An xdist worker has its base temp folder, ``popen-gw<n>``, inside the one of its run.

    :param base_temp: the base temp folder of a test process
    """
    run = base_temp.parent if base_temp.name.startswith("popen-") else base_temp
    return run.parent


def hold_owner_lock(base_temp: Path) -> None:
    """Mark a base temp folder as the one of a live process, until this process ends.

    Nothing closes the descriptor: an unlocked folder with a running server in it is what
    ``stop_servers_of_dead_runs`` looks for. A program this process starts does not inherit it.

    :param base_temp: the base temp folder of this process, before a server starts in it
    """
    descriptor = os.open(base_temp / OWNER_LOCK, os.O_RDONLY | os.O_CREAT, 0o600)
    fcntl.flock(descriptor, fcntl.LOCK_EX)


def running_servers(base_temp: Path) -> dict[int, Path]:
    """Find the PostgreSQL servers that run on a data folder under a base temp folder.

    pytest-postgresql keeps the data in ``<folder of the fixture>/data-<port>``.

    :param base_temp: the base temp folder of one test process
    :return: the data folder of each server, by the pid of the server
    """
    servers = {}
    for pid_file in base_temp.glob("*/*/postmaster.pid"):
        data = pid_file.parent.resolve()
        try:
            pid = int(pid_file.read_text(encoding="utf-8").splitlines()[0])
        except (OSError, ValueError, IndexError):
            continue
        if _serves(pid, data):
            servers[pid] = data
    return servers


def stop_servers_of_dead_runs(runs: Path) -> list[Path]:
    """Stop every server whose test process is gone, and leave the others alone.

    A folder with no lock file belongs to a run that never took one, so it is not read at all.

    :param runs: the folder that holds the base temp folders of the runs
    :return: the data folders of the servers that were stopped
    """
    stopped = []
    locks = {
        lock.resolve()
        for pattern in (f"*/{OWNER_LOCK}", f"*/popen-*/{OWNER_LOCK}")
        for lock in runs.glob(pattern)
    }
    for lock in sorted(locks):
        with _taken(lock) as owner_is_dead:
            if owner_is_dead:
                servers = running_servers(lock.parent)
                stopped += [data for pid, data in servers.items() if _stop(pid, data)]
    return stopped


@contextmanager
def _taken(lock: Path) -> Iterator[bool]:
    """Try to take the lock of another process, and give it back at the end.

    :param lock: the lock file
    :yield: whether it was free, so that its owner is dead and nobody else is cleaning up
    """
    try:
        descriptor = os.open(lock, os.O_RDONLY)
    except OSError:
        yield False
        return
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            free = True
        except OSError:
            free = False
        yield free
    finally:
        os.close(descriptor)


def _serves(pid: int, data: Path) -> bool:
    """Tell whether a pid is a server on this data folder, and not a later process with its pid."""
    command = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["ps", "-ww", "-p", str(pid), "-o", "command="],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return f" -D {data} " in command


def _stop(pid: int, data: Path) -> bool:
    """Ask a server for a fast shutdown and wait for it.

    SIGINT is PostgreSQL's fast shutdown, which frees the shared memory. SIGKILL would leave it.
    """
    try:
        os.kill(pid, signal.SIGINT)
    except ProcessLookupError:
        return True
    deadline = time.monotonic() + _STOP_TIMEOUT_SECONDS
    while _serves(pid, data):
        if time.monotonic() > deadline:
            warnings.warn(f"PostgreSQL server {pid} of a dead run did not stop", stacklevel=2)
            return False
        time.sleep(0.05)
    return True
