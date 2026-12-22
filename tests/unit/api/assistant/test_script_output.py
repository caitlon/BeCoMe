"""Tests of what the two operator scripts write when something in a run fails.

Each script runs as ``__main__`` in a process of its own, with the call that would reach a
database or a model server replaced. No test opens a connection.
"""

import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import NamedTuple

import pytest

from tests import network_guard

_ROOT = Path(__file__).resolve().parents[4]
_SCRIPTS = _ROOT / "scripts" / "assistant"

# Logs an exception as the application and as a library would, then ends
# the run as ``MODE`` says: with the exception itself or with a finished build.
_RUN = """
import logging, os, runpy, sys

from tests import network_guard

network_guard.install()

script, patched, *arguments = sys.argv[1:]
module, name = patched.rsplit(".", 1)
marker = os.environ["MARKER"]


def report():
    try:
        raise ValueError(marker)
    except ValueError as exc:
        logging.getLogger("api.assistant.probe").error("own record", exc_info=True)
        logging.getLogger("some_library").warning("lost %s", exc, exc_info=True)


async def build(*args, **kwargs):
    from api.assistant.rag.pipeline import BuildReport

    report()
    if os.environ["MODE"] == "fail":
        raise RuntimeError(marker)
    return BuildReport(chunk_count=5, flagged=[])


def engine(url):
    report()
    raise RuntimeError(marker)


setattr(__import__(module, fromlist=[name]), name, build if name == "build_collection" else engine)
sys.argv = [script, *arguments]
runpy.run_path(script, run_name="__main__")
"""

_INGEST = (
    "ingest.py",
    "api.assistant.rag.pipeline.build_collection",
    ["--name", "docs_x", "--strategy", "fixed"],
)
_EVAL = ("eval_retrieval.py", "api.assistant.rag.store.make_engine", ["--collection", "docs_x"])


class _Ended(NamedTuple):
    """How a script ended and what it wrote."""

    code: int
    out: str
    err: str


def _run(tmp_path: Path, call: tuple[str, str, list[str]], marker: str, mode: str) -> _Ended:
    """Run a script with a bare environment, away from any ``.env`` and from the network."""
    script, patched, arguments = call
    refused = tmp_path / "refused.jsonl"
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell; sys.executable is trusted
        [sys.executable, "-c", _RUN, str(_SCRIPTS / script), patched, *arguments],
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "PYTHONPATH": str(_ROOT),
            "SECRET_KEY": uuid.uuid4().hex,
            "MARKER": marker,
            "MODE": mode,
            network_guard.LOG_ENV: str(refused),
        },
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert not refused.exists(), refused.read_text()
    return _Ended(result.returncode, result.stdout, result.stderr)


@pytest.mark.parametrize("call", [_INGEST, _EVAL], ids=["ingest", "eval_retrieval"])
def test_a_failed_run_names_its_exceptions_without_their_text(tmp_path, call):
    """
    GIVEN a run in which the application and a library log an exception that holds a marker
    WHEN the run then ends on another exception with that marker
    THEN the script exits with 1 and prints nothing on stdout
    AND stderr has each record, the types and the frame that raised, without the marker
    """
    marker = f"sentinel-{uuid.uuid4().hex}"

    ended = _run(tmp_path, call, marker, "fail")

    assert ended.code == 1, ended.err
    assert ended.out == ""
    assert "own record\n" in ended.err
    assert "lost %s [" in ended.err
    assert "Unhandled exception ended the process\n" in ended.err
    assert "in _main" in ended.err
    assert ended.err.rstrip().endswith("RuntimeError")
    assert marker not in ended.err


def test_a_finished_build_prints_what_it_printed_before(tmp_path):
    """
    GIVEN a build that succeeds although a record with an exception was logged on the way
    WHEN the ingest script ends
    THEN stdout is the count line alone, and the marker is not on stderr
    """
    marker = f"sentinel-{uuid.uuid4().hex}"

    ended = _run(tmp_path, _INGEST, marker, "succeed")

    assert (ended.code, ended.out) == (0, "Built collection 'docs_x': 5 chunks\n")
    assert marker not in ended.err
