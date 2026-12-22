"""Guard tests that tie each pip-audit exception in CI to the pin it was accepted for.

pip-audit stays silent about an ignored advisory that no longer applies, so without these tests
an exception would outlive the update that fixes it.
"""

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
# Advisory id to the exact requirement of pyproject.toml it was accepted for.
ACCEPTED = {"GHSA-rr9w-vmjp-9cg9": "pillow==13.0.0"}
IGNORE_OPTION = re.compile(r"--ignore-vuln[=\s]+(\S+)")


def ignored_advisories(text: str) -> list[str]:
    """Return the advisory ids a file tells pip-audit to ignore.

    :param text: The file content
    :return: Every id given to ``--ignore-vuln``, in order
    """
    return IGNORE_OPTION.findall(text)


def declared_requirements(config: dict) -> set[str]:
    """Collect the requirement strings of a parsed pyproject.toml.

    :param config: The parsed file
    :return: The requirements of the project, its extras and its dependency groups
    """
    lists = [
        config["project"]["dependencies"],
        *config["project"]["optional-dependencies"].values(),
        *config.get("dependency-groups", {}).values(),
    ]
    return {entry for entries in lists for entry in entries if isinstance(entry, str)}


def stale_exceptions(accepted: dict[str, str], requirements: set[str]) -> list[str]:
    """Find the exceptions whose pinned requirement is no longer declared.

    :param accepted: Advisory id to the requirement it was accepted for
    :param requirements: The declared requirements
    :return: The ids whose requirement is not among them
    """
    return [advisory for advisory, pin in accepted.items() if pin not in requirements]


def test_ci_ignores_exactly_the_accepted_advisories() -> None:
    """GIVEN ci.yml WHEN its --ignore-vuln options are read THEN they are the accepted ids."""
    text = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert sorted(ignored_advisories(text)) == sorted(ACCEPTED)


def test_each_exception_still_matches_its_pin() -> None:
    """GIVEN pyproject.toml WHEN its pins are read THEN each accepted requirement is declared."""
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    stale = stale_exceptions(ACCEPTED, declared_requirements(config))

    assert stale == [], (
        f"The pin moved for {stale}: check whether the advisory still applies, then remove the "
        "exception from ci.yml and ACCEPTED, or update the pin in ACCEPTED."
    )


@pytest.mark.parametrize(
    ("requirement", "expected"),
    [
        ("pillow==13.0.1", ["GHSA-rr9w-vmjp-9cg9"]),
        ("pillow==13.0.0", []),
    ],
)
def test_stale_exceptions_reports_a_moved_pin(requirement: str, expected: list[str]) -> None:
    """GIVEN a pillow requirement WHEN checked THEN only a moved pin is reported."""
    assert stale_exceptions(ACCEPTED, {requirement}) == expected


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("uv run pip-audit --ignore-vuln A -r all.txt", ["A"]),
        ("uv run pip-audit --ignore-vuln=A -r all.txt", ["A"]),
        ("uv run pip-audit --ignore-vuln A --ignore-vuln B", ["A", "B"]),
        ("uv run pip-audit --timeout 30 -r all.txt", []),
    ],
)
def test_ignored_advisories_reads_every_option(command: str, expected: list[str]) -> None:
    """GIVEN a pip-audit command WHEN read THEN every ignored id is returned in order."""
    assert ignored_advisories(command) == expected
