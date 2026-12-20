"""Guard tests for how coverage is switched on, so the report keeps one row per file.

Two traps sit in the coverage setup. A ``--cov=<dir>`` option (or a ``source`` setting) makes
coverage.py name each file in the XML report by its path under that directory, so
``api/exceptions.py`` and ``src/exceptions.py`` collide and SonarCloud sees one file for two.
And pytest-cov's ``--cov`` takes an optional value, so a bare ``--cov`` that sits directly before
a test path takes that path as its value and the path is never collected.
"""

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
PYTEST_FILES = (
    ".github/workflows/ci.yml",
    "scripts/ci/ci-local.sh",
    "scripts/ci/sonar-local.sh",
)

# A bare `--cov` (not `--cov=...`, not `--cov-report` and the other `--cov-` options) followed
# by whitespace and a word that does not start with `-`: pytest-cov reads that word as the
# value of `--cov`. A `--cov` before another option or at the end of the line is safe.
BARE_COV_BEFORE_PATH = re.compile(r"--cov(?![-=\w])\s+(?!-)\S")


def addopts_problems(addopts: list[str]) -> list[str]:
    """Check the ``addopts`` list of the pytest configuration.

    :param addopts: The tokens of ``addopts``
    :return: The problems found, empty when ``--cov`` is bare and followed by an option
    """
    problems = [
        f"{token}: name the packages with source_dirs"
        for token in addopts
        if token.startswith("--cov=")
    ]
    if "--cov" not in addopts:
        problems.append("addopts has no bare --cov")
        return problems
    after = addopts[addopts.index("--cov") + 1 :]
    if not after:
        problems.append("--cov is the last token and would take a test path as its value")
    elif not after[0].startswith("-"):
        problems.append(f"--cov is followed by {after[0]!r}, which it would take as its value")
    return problems


def pytest_commands(text: str) -> list[str]:
    """Return the logical lines of a file that mention pytest, backslash continuations joined.

    :param text: The file content
    :return: The lines that contain ``pytest``
    """
    logical = re.sub(r"\\\r?\n", " ", text).splitlines()
    return [line for line in logical if "pytest" in line]


def test_addopts_has_a_bare_cov_followed_by_an_option() -> None:
    """GIVEN pyproject.toml WHEN its addopts are read THEN --cov is bare and not last."""
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    addopts = config["tool"]["pytest"]["ini_options"]["addopts"]

    assert addopts_problems(addopts) == []


def test_coverage_names_the_packages_with_source_dirs_only() -> None:
    """GIVEN pyproject.toml WHEN [tool.coverage.run] is read THEN source_dirs names api and src."""
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    run = config["tool"]["coverage"]["run"]

    assert run["source_dirs"] == ["api", "src"]
    assert "source" not in run
    assert "source_pkgs" not in run


@pytest.mark.parametrize("relative", PYTEST_FILES)
def test_no_file_names_a_cov_root(relative: str) -> None:
    """GIVEN a workflow or script WHEN it is read THEN no --cov=src or --cov=api is left."""
    text = (ROOT / relative).read_text(encoding="utf-8")

    assert "--cov=src" not in text
    assert "--cov=api" not in text


@pytest.mark.parametrize("relative", PYTEST_FILES)
def test_no_pytest_command_passes_cov_directly_before_a_path(relative: str) -> None:
    """GIVEN a workflow or script WHEN its pytest lines are read THEN no bare --cov precedes a path."""
    text = (ROOT / relative).read_text(encoding="utf-8")

    offenders = [line for line in pytest_commands(text) if BARE_COV_BEFORE_PATH.search(line)]

    assert offenders == []


@pytest.mark.parametrize("relative", PYTEST_FILES)
def test_every_file_runs_pytest_with_a_bare_cov(relative: str) -> None:
    """GIVEN a workflow or script WHEN its pytest lines are read THEN one of them turns --cov on."""
    text = (ROOT / relative).read_text(encoding="utf-8")

    assert any(re.search(r"--cov(?![-=\w])", line) for line in pytest_commands(text))


@pytest.mark.parametrize(
    ("addopts", "expected"),
    [
        (["-v", "--cov", "-n", "logical"], 0),
        (["-v", "-n", "logical", "--cov"], 1),
        (["-v", "--cov", "tests/unit"], 1),
        (["-v", "-n", "logical", "--cov=src", "--cov=api"], 3),
        (["-v", "-n", "logical"], 1),
    ],
)
def test_addopts_check_catches_the_known_mistakes(addopts: list[str], expected: int) -> None:
    """GIVEN an addopts list WHEN checked THEN each known mistake is reported."""
    assert len(addopts_problems(addopts)) == expected


@pytest.mark.parametrize(
    ("line", "flagged"),
    [
        ("uv run pytest tests/unit/ tests/integration/ --cov --cov-report=xml", False),
        ("uv run pytest tests/unit/ --cov --cov-fail-under=98", False),
        ("uv run pytest --cov-report=xml tests/unit/", False),
        ("uv run pytest tests/unit/ --cov", False),
        ("uv run pytest tests/unit/ --cov=src tests/", False),
        ("uv run pytest --cov tests/unit/", True),
        ("uv run pytest --cov   tests/unit/ --cov-report=xml", True),
        ("uv run pytest --cov ./tests", True),
    ],
)
def test_bare_cov_pattern_flags_only_a_path_after_cov(line: str, flagged: bool) -> None:
    """GIVEN a pytest line WHEN matched THEN only a path right after a bare --cov is flagged."""
    assert bool(BARE_COV_BEFORE_PATH.search(line)) is flagged


def test_continued_lines_are_joined_before_matching() -> None:
    """GIVEN --cov at the end of a continued line WHEN joined THEN the next line's path is seen."""
    text = "uv run pytest --cov \\\n  tests/unit/ \\\n  --cov-report=xml\n"

    offenders = [line for line in pytest_commands(text) if BARE_COV_BEFORE_PATH.search(line)]

    assert len(offenders) == 1
