"""Tests of what the operator scripts write when something in a run fails.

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

from tests.guards import network_guard

_ROOT = Path(__file__).resolve().parents[4]
_SCRIPTS = _ROOT / "scripts" / "assistant"

# Runs a script, with the function ``PATCHED`` names replaced by one that logs an exception as
# the application and as a library would, loses a thread and a finaliser and then raises, or by
# one that finishes a build.
_RUN = """
import importlib, logging, os, runpy, sys, threading

from tests.guards import network_guard

network_guard.install()

marker = os.environ["MARKER"]


def report():
    try:
        raise ValueError(marker)
    except ValueError as exc:
        logging.getLogger("api.assistant.probe").error("own record", exc_info=True)
        logging.getLogger("some_library").warning("lost %s", exc, exc_info=True)


class Finalised:
    def __del__(self):
        raise RuntimeError(marker)


def lose():
    raise LookupError(marker)


def fail(*args, **kwargs):
    report()
    thread = threading.Thread(target=lose)
    thread.start()
    thread.join()
    Finalised()
    raise RuntimeError(marker)


async def build(*args, **kwargs):
    from api.assistant.rag.pipeline import BuildReport

    report()
    return BuildReport(chunk_count=5, flagged=[])


if os.environ["PATCHED"]:
    module, name = os.environ["PATCHED"].rsplit(".", 1)
    stand_in = {"fail": fail, "build": build}[os.environ["STAND_IN"]]
    setattr(importlib.import_module(module), name, stand_in)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class _Ended(NamedTuple):
    """How a script ended and what it wrote."""

    code: int
    out: str
    err: str


def _run(
    tmp_path: Path,
    script: str,
    *arguments: str,
    patched: str = "",
    stand_in: str = "",
    secret_key: bool = True,
    **env: str,
) -> tuple[_Ended, str]:
    """Run a script with a bare environment, away from any ``.env`` and from the network.

    :param secret_key: Whether the environment holds a ``SECRET_KEY``, which the application's
        settings require.

    :return: How it ended, and the marker its exceptions held.
    """
    marker = f"sentinel-{uuid.uuid4().hex}"
    refused = tmp_path / "refused.jsonl"
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell; sys.executable is trusted
        [sys.executable, "-c", _RUN, str(_SCRIPTS / script), *arguments],
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "PYTHONPATH": str(_ROOT),
            **({"SECRET_KEY": uuid.uuid4().hex} if secret_key else {}),
            "MARKER": marker,
            "PATCHED": patched,
            "STAND_IN": stand_in,
            network_guard.LOG_ENV: str(refused),
            **env,
        },
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert not refused.exists(), refused.read_text()
    return _Ended(result.returncode, result.stdout, result.stderr), marker


@pytest.mark.parametrize(
    ("script", "arguments", "patched"),
    [
        (
            "ingest.py",
            ["--name", "docs_x"],
            "api.assistant.rag.pipeline.build_collection",
        ),
        ("eval_retrieval.py", ["--collection", "docs_x"], "api.assistant.rag.store.make_engine"),
        ("captions.py", ["missing"], "api.assistant.rag.pipeline.load_corpus"),
        ("seed_eval_fixtures.py", ["--password", "x"], "api.db.engine.create_db_and_tables"),
        (
            "grade_answers.py",
            ["--answers", "a", "--questions", "q", "--output", "o"],
            "scripts.assistant.eval_rows.read_jsonl",
        ),
    ],
)
def test_a_failed_run_names_its_exceptions_without_their_text(tmp_path, script, arguments, patched):
    """
    GIVEN a run in which the application and a library log an exception that holds a marker
    AND a thread and a finaliser each end on an exception with that marker
    WHEN the run then ends on another one
    THEN the script exits with 1 and prints nothing on stdout
    AND stderr has each record, the types and the frame that raised, without the marker
    """
    ended, marker = _run(
        tmp_path,
        script,
        *arguments,
        patched=patched,
        stand_in="fail",
        ASSISTANT_CAPTIONS_FILE="captions.json",
        DATABASE_URL="sqlite:///never-opened.db",
    )

    assert ended.code == 1, ended.err
    assert ended.out == ""
    assert "own record\n" in ended.err
    assert "lost %s [" in ended.err
    assert "Unhandled exception in a thread\n" in ended.err
    assert "\nLookupError\n" in ended.err
    assert "Unraisable exception\n" in ended.err
    assert "in __del__\n" in ended.err
    assert "Unhandled exception ended the process\n" in ended.err
    assert "in fail\n" in ended.err
    assert ended.err.rstrip().endswith("RuntimeError")
    assert marker not in ended.err


def test_a_finished_build_prints_what_it_printed_before(tmp_path):
    """
    GIVEN a build that succeeds although a record with an exception was logged on the way
    WHEN the ingest script ends
    THEN stdout is the count line alone, and the marker is not on stderr
    """
    ended, marker = _run(
        tmp_path,
        "ingest.py",
        "--name",
        "docs_x",
        patched="api.assistant.rag.pipeline.build_collection",
        stand_in="build",
    )

    assert (ended.code, ended.out) == (0, "Built collection 'docs_x': 5 chunks\n")
    assert marker not in ended.err


@pytest.mark.parametrize(
    ("script", "arguments", "said"),
    [
        (
            "ingest.py",
            ["--name", "docs_x"],
            "SetupError: no captions file configured: set ASSISTANT_CAPTIONS_FILE",
        ),
        (
            "ingest.py",
            ["--name", "Not-A-Name"],
            "SetupError: collection name 'Not-A-Name' is not a plain identifier",
        ),
        (
            "eval_retrieval.py",
            ["--collection", "docs_x"],
            "SetupError: ASSISTANT_VECTOR_DB_URL is not set",
        ),
        (
            "eval_retrieval.py",
            ["--collection", "docs_x", "--golden-set", "missing.jsonl"],
            "MissingFileError: golden set not found: missing.jsonl",
        ),
        (
            "eval_retrieval.py",
            ["--collection", "docs_x", "--golden-set", "broken"],
            "SetupError: broken: line 2 is not valid JSON",
        ),
        (
            "captions.py",
            ["missing", "--overlap-pct", "200"],
            "SetupError: no chunk of 500 characters with an overlap of 200 percent",
        ),
        (
            "captions.py",
            ["missing", "--size", "0"],
            "SetupError: no chunk of 0 characters",
        ),
        (
            "eval_retrieval.py",
            ["--collection", "docs_x", "--golden-set", "."],
            "SetupError: golden set is a folder, not a file: .",
        ),
        (
            "captions.py",
            ["missing", "--out", "."],
            "SetupError: --out is a folder, not a file: .",
        ),
        (
            "captions.py",
            ["missing", "--out", "nowhere/batch.json"],
            "MissingFileError: the folder of --out does not exist: nowhere/batch.json",
        ),
    ],
)
def test_a_run_that_cannot_start_says_what_to_put_right(tmp_path, script, arguments, said):
    """
    GIVEN a setting, a file or an argument that is missing or wrong
    WHEN the script runs
    THEN it exits with 1 and stderr says which one it is
    """
    marker = f"sentinel-{uuid.uuid4().hex}"
    (tmp_path / "broken").write_text(f'{{}}\n{{"question": {marker}\n')
    captions = tmp_path / "captions.json"
    captions.write_text("{}")
    unset = "no captions file configured" in said
    environment = {} if unset else {"ASSISTANT_CAPTIONS_FILE": str(captions)}

    ended, _ = _run(tmp_path, script, *arguments, **environment)

    assert ended.code == 1
    assert said in ended.err
    assert marker not in ended.err


@pytest.mark.parametrize(
    ("content", "said"),
    [
        (None, "SetupError: captions file is a folder, not a file: "),
        ('{"key": sentinel}', "SetupError: captions file is not valid JSON: "),
    ],
)
def test_a_captions_file_that_cannot_be_read_is_not_a_first_run(tmp_path, content, said):
    """
    GIVEN a captions setting that names a folder, or a file with broken JSON
    WHEN the captions script looks for missing captions
    THEN it stops and does not report every chunk as missing
    AND the content of the file is not printed
    """
    path = tmp_path / "captions.json"
    if content is None:
        path.mkdir()
    else:
        path.write_text(content)

    ended, _ = _run(
        tmp_path,
        "captions.py",
        "missing",
        ASSISTANT_CAPTIONS_FILE=str(path),
    )

    assert (ended.code, ended.out) == (1, "")
    assert said in ended.err
    assert "sentinel" not in ended.err


def test_the_grader_s_help_needs_no_setting_of_the_application(tmp_path):
    """
    GIVEN an empty folder and an environment without SECRET_KEY
    WHEN the grader runs with --help
    THEN it exits 0 and prints its usage
    """
    ended, _ = _run(tmp_path, "grade_answers.py", "--help", secret_key=False)

    assert ended.code == 0, ended.err
    assert "--answers" in ended.out


def test_seeding_refuses_a_folder_as_its_output_before_it_writes(tmp_path):
    """
    GIVEN an output argument that names a folder
    WHEN the fixture script runs
    THEN it stops with its refusal code and says why, and no database file was made
    """
    ended, _ = _run(
        tmp_path,
        "seed_eval_fixtures.py",
        "--password",
        "x",
        "--output",
        ".",
        DATABASE_URL="sqlite:///never-made.db",
    )

    assert (ended.code, ended.out) == (2, "")
    assert "Refusing to seed: --output is a folder: ." in ended.err
    assert not (tmp_path / "never-made.db").exists()
