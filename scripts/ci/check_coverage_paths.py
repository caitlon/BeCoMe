#!/usr/bin/env python3
"""Fail when the Python coverage report does not name every tracked file exactly once.

SonarCloud maps the rows of ``coverage.xml`` to files by the ``filename`` attribute of each
``<class>`` element. When coverage.py names files by their path under a ``--cov`` root,
``api/exceptions.py`` and ``src/exceptions.py`` both become ``exceptions.py`` and one row
overwrites the other, so a file shows a wrong coverage or none at all. This check reads the
report and refuses it when a ``filename`` appears on more than one row, or when the set of
filenames differs from the Python files git tracks under ``api/`` and ``src/``. A missing,
unreadable or empty report fails too, so a dropped report setting cannot pass silently.

Usage::

    python scripts/ci/check_coverage_paths.py COVERAGE_XML

Run it from the repository root, since the tracked files are listed with ``git ls-files``
in the current directory. Run it on a clean checkout, as CI does: a local tree with untracked
``.py`` files under ``api/`` or ``src/`` makes coverage measure them and the check name them as
extra. ``COVERAGE_XML`` is written by ``pytest --cov-report=xml:...``.
Exit status: 0 when the report names each tracked file once, 1 on any problem, 2 on bad
arguments.
"""

import argparse
import subprocess
import sys
from collections import Counter
from pathlib import Path
from xml.parsers import expat

MAX_LISTED = 10
GIT_PATHSPECS = ("api/*.py", "src/*.py")


def tracked_files() -> set[str]:
    """List the Python files git tracks under ``api/`` and ``src/``.

    :return: The paths relative to the repository root, with forward slashes, exactly as git
        stores them
    :raises OSError: When git cannot be started
    :raises subprocess.CalledProcessError: When git fails, for example outside a repository
    """
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["git", "ls-files", "-z", "--", *GIT_PATHSPECS],  # noqa: S607 - git is resolved from PATH
        capture_output=True,
        text=True,
        check=True,
    )
    return {path for path in result.stdout.split("\0") if path}


def report_filenames(path: Path) -> list[str]:
    """Read the ``filename`` of every ``<class>`` element of a coverage XML report.

    The report is read with expat directly and refused when it declares a DTD or an entity, so
    no entity is ever expanded and no external resource is fetched.

    :param path: The report file
    :return: The filenames in report order, repeats included
    :raises OSError: When the file cannot be read
    :raises expat.ExpatError: When the file is not XML
    :raises ValueError: When the report declares a DTD or an entity, has no ``<class>``
        element or has one without a ``filename``
    """
    names: list[str] = []

    def start_element(tag: str, attributes: dict[str, str]) -> None:
        if tag != "class":
            return
        filename = attributes.get("filename")
        if not filename:
            raise ValueError("a <class> element has no filename")
        names.append(filename)

    def refuse_dtd(*_args: object) -> None:
        raise ValueError(
            "the report declares a DTD or an entity, which a coverage.py report never does"
        )

    parser = expat.ParserCreate()
    parser.StartElementHandler = start_element
    parser.StartDoctypeDeclHandler = refuse_dtd
    parser.EntityDeclHandler = refuse_dtd
    with path.open("rb") as handle:
        parser.ParseFile(handle)
    if not names:
        raise ValueError("the report has no <class> element")
    return names


def _listed(label: str, names: list[str]) -> list[str]:
    """Format one kind of problem as a header line and at most ``MAX_LISTED`` names.

    :param label: What the names have in common
    :param names: The names, in any order
    :return: The lines to print; a count of the rest closes a longer list
    """
    ordered = sorted(names)
    lines = [f"{len(ordered)} {label}"]
    lines.extend(f"  {name}" for name in ordered[:MAX_LISTED])
    if len(ordered) > MAX_LISTED:
        lines.append(f"  ... and {len(ordered) - MAX_LISTED} more")
    return lines


def compare(filenames: list[str], expected: set[str]) -> list[str]:
    """Compare the filenames of a report with the files that should be in it.

    :param filenames: The filenames of the report, repeats included
    :param expected: The tracked files the report must name
    :return: The problems found, empty when each expected file appears once and nothing else does
    """
    counts = Counter(filenames)
    duplicated = [name for name, count in counts.items() if count > 1]
    missing = sorted(expected - counts.keys())
    extra = sorted(counts.keys() - expected)
    problems: list[str] = []
    if duplicated:
        problems.extend(_listed("filename(s) on more than one row, so a row is lost", duplicated))
    if missing:
        problems.extend(_listed("tracked file(s) missing from the report", missing))
    if extra:
        problems.extend(_listed("report filename(s) that are not tracked files", extra))
    return problems


def check_report(path: Path) -> tuple[list[str], str]:
    """Check one coverage XML report against the tracked files.

    :param path: The report file
    :return: The problems found (empty when the report is fine) and the one-line summary
    """
    try:
        filenames = report_filenames(path)
    except (OSError, expat.ExpatError, ValueError) as error:
        return [f"{path}: no usable coverage report ({error})"], ""
    try:
        expected = tracked_files()
    except (OSError, subprocess.CalledProcessError) as error:
        return [f"could not list the tracked Python files with git ({error})"], ""
    problems = compare(filenames, expected)
    summary = f"Coverage report: {len(filenames)} files, each tracked file named once"
    return problems, summary


def main(argv: list[str]) -> int:
    """Run the check over one report.

    :param argv: The command-line arguments, without the program name
    :return: The exit status, 1 when the report repeats a filename or its filenames differ
        from the tracked files
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("report", type=Path, help="coverage.py XML report file")
    args = parser.parse_args(argv)

    problems, summary = check_report(args.report)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    print(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
