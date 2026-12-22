#!/usr/bin/env python3
"""Read the JSON report of a Playwright run: name its flaky tests and fail on a broken run.

A flaky test failed first and passed on a retry, so the run stays green and nobody sees it.
Each one is reported as a GitHub warning with its browser and the first line of its first
error, and all of them go into the ``--summary`` file. ``--output`` gets their number as
``flaky=N``, so that the workflow can keep the report. They fail nothing.

The run fails on an unexpected failure or an error outside the tests (the report's top-level
``errors``, such as a global setup failure or a worker crash). With ``--min-tests`` it also
fails on a skipped test or on fewer tests than that: a spec that skips itself reports success,
so a shard whose specs all skip stays green. The assistant specs do this when
``VITE_ASSISTANT_ENABLED`` does not reach the Playwright container. A missing or unreadable
report fails too, so a dropped reporter setting cannot pass silently.

Usage::

    python scripts/ci/check_e2e_report.py [--min-tests N] [--summary FILE] [--output FILE] REPORT.json

``REPORT.json`` is written by Playwright's ``json`` reporter to the file named by the
``PLAYWRIGHT_JSON_OUTPUT_FILE`` variable. The counts come from the report's top-level
``stats`` object. Flaky tests count as ran.
Exit status: 0 when the run is sound, 1 on any problem, 2 on bad arguments.
"""

import argparse
import json
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# GitHub shows at most this many warnings of one step too.
MAX_LISTED = 10
COUNT_KEYS = ("expected", "skipped", "unexpected", "flaky")
SPEC_DIR = "frontend/e2e"
ANSI = re.compile(r"\x1b\[[0-9;]*m")


@dataclass(frozen=True)
class FlakyTest:
    """A test that failed first and passed on a retry.

    :ivar file: The spec file, relative to the repository root
    :ivar line: The line of the test in that file
    :ivar title: The titles of its describe blocks and its own
    :ivar browser: The Playwright project it ran in
    :ivar error: The first line of the error of its first failed attempt
    """

    file: str
    line: int
    title: str
    browser: str
    error: str


def _positive_int(text: str) -> int:
    """Parse a command-line value that must be an integer of at least 1.

    :param text: The argument as typed
    :return: The parsed integer
    :raises argparse.ArgumentTypeError: When the text is not an integer or is below 1
    """
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not an integer") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"{value} is not a positive integer")
    return value


def _is_count(value: object) -> bool:
    """Tell whether a report value is a plain integer count, booleans excluded."""
    return isinstance(value, int) and not isinstance(value, bool)


def _first_line(error: object) -> str:
    """Return the first line of a report error's ``message``, or ``?`` when it has none."""
    message = error.get("message") if isinstance(error, dict) else None
    if not isinstance(message, str) or not message.strip():
        return "?"
    return ANSI.sub("", message).strip().splitlines()[0]


def _dicts(value: object) -> list[dict[str, Any]]:
    """Return the dictionaries of a list, and nothing for any other value."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _tests(
    suites: object, status: str, titles: tuple[str, ...] = ()
) -> Iterator[tuple[dict[str, Any], dict[str, Any], str]]:
    """Walk the suites of a report and yield each test with the given status.

    The walk tolerates missing or wrongly typed keys, since a partial report is the case
    this check exists for.

    :param suites: The ``suites`` list of the report or of one suite
    :param status: The status to look for, such as ``skipped``
    :param titles: The titles of the describe blocks around ``suites``
    :return: The spec, the test and its full title, in report order
    """
    for suite in _dicts(suites):
        for spec in _dicts(suite.get("specs")):
            for test in _dicts(spec.get("tests")):
                if test.get("status") == status:
                    yield spec, test, " > ".join((*titles, str(spec.get("title", "?"))))
        for inner in _dicts(suite.get("suites")):
            yield from _tests([inner], status, (*titles, str(inner.get("title", "?"))))


def flaky_tests(report: dict[str, Any]) -> list[FlakyTest]:
    """List the tests of a report that failed first and passed on a retry.

    :param report: The parsed JSON report
    :return: One entry per test and browser, in report order
    """
    found = []
    for spec, test, title in _tests(report.get("suites"), "flaky"):
        errors = [result.get("error") for result in _dicts(test.get("results"))]
        line = spec.get("line")
        found.append(
            FlakyTest(
                file=f"{SPEC_DIR}/{spec.get('file', '?')}",
                line=line if isinstance(line, int) else 1,
                title=title,
                browser=str(test.get("projectName", "?")),
                error=_first_line(next((error for error in errors if error), None)),
            )
        )
    return found


def _escape(text: str, *, is_property: bool = False) -> str:
    """Escape text for a workflow command, as the ``@actions/core`` package does."""
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if is_property else text


def _cell(text: str) -> str:
    """Return text as a code span that cannot break out of a Markdown table cell."""
    return f"`{' '.join(text.split()).replace('`', chr(39)).replace('|', chr(92) + '|')}`"


def _print_warnings(tests: list[FlakyTest]) -> None:
    """Print a GitHub warning for each flaky test, up to the number GitHub shows."""
    for test in tests[:MAX_LISTED]:
        file = _escape(test.file, is_property=True)
        message = _escape(f"[{test.browser}] {test.title}: {test.error}")
        print(f"::warning file={file},line={test.line},title=Passed only on a retry::{message}")


def _summary(tests: list[FlakyTest]) -> str:
    """Return the Markdown section that lists every flaky test."""
    rows = [f"| {_cell(test.title)} | {test.browser} | {_cell(test.error)} |" for test in tests]
    head = [
        f"### Passed only on a retry: {len(tests)}",
        "",
        "| Test | Browser | Error of the first attempt |",
        "| --- | --- | --- |",
    ]
    return "\n".join([*head, *rows]) + "\n\n"


def _append(path: Path, text: str) -> None:
    """Add text to the end of a file that other steps may have written to."""
    with path.open("a", encoding="utf-8") as handle:
        handle.write(text)


def check_report(path: Path, min_tests: int | None) -> tuple[list[str], str, list[FlakyTest]]:
    """Check one Playwright JSON report.

    :param path: The report file
    :param min_tests: The least number of tests that must have run, none of them skipped, or
        None when the run may skip tests
    :return: The problems found (empty when the run is fine), the one-line summary and the
        flaky tests
    """
    missing = (
        f"{path}: no usable Playwright report; the json reporter or PLAYWRIGHT_JSON_OUTPUT_FILE "
        "may not have reached Playwright"
    )
    try:
        report: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return [f"{missing} ({error})"], "", []
    stats = report.get("stats") if isinstance(report, dict) else None
    if not isinstance(stats, dict) or not all(_is_count(stats.get(k)) for k in COUNT_KEYS):
        return [f"{missing} (no `stats` object with integer counts)"], "", []
    errors = report.get("errors", [])
    if not isinstance(errors, list):
        return [f"{missing} (`errors` is not a list)"], "", []

    expected, skipped = stats["expected"], stats["skipped"]
    unexpected, flaky = stats["unexpected"], stats["flaky"]
    ran = expected + flaky
    problems: list[str] = []
    if min_tests is not None and skipped > 0:
        problems.append(f"{skipped} test(s) skipped, none may be; the shard's flag may be unset")
        titles = [
            f"{spec.get('file', '?')}: {spec.get('title', '?')}"
            for spec, _, _ in _tests(report.get("suites"), "skipped")
        ]
        problems.extend(f"  skipped: {title}" for title in titles[:MAX_LISTED])
        if len(titles) > MAX_LISTED:
            problems.append(f"  ... and {len(titles) - MAX_LISTED} more")
    if unexpected > 0:
        problems.append(f"{unexpected} test(s) failed unexpectedly")
    if errors:
        problems.append(f"{len(errors)} error(s) outside the tests")
        problems.extend(f"  error: {_first_line(error)}" for error in errors[:MAX_LISTED])
        if len(errors) > MAX_LISTED:
            problems.append(f"  ... and {len(errors) - MAX_LISTED} more")
    if min_tests is not None and ran < min_tests:
        problems.append(f"only {ran} test(s) ran, at least {min_tests} expected")
    summary = f"E2E report: {ran} ran ({expected} passed, {flaky} flaky), {skipped} skipped"
    return problems, summary, flaky_tests(report)


def main(argv: list[str]) -> int:
    """Run the check over one report.

    :param argv: The command-line arguments, without the program name
    :return: The exit status, 1 when the run failed tests, reported errors outside the tests,
        or missed the floor
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("report", type=Path, help="Playwright JSON report file")
    parser.add_argument(
        "--min-tests",
        type=_positive_int,
        help="least number of tests that must have run (flaky ones included), none skipped",
    )
    parser.add_argument("--summary", type=Path, help="Markdown file that gets the flaky tests")
    parser.add_argument("--output", type=Path, help="file that gets their number as flaky=N")
    args = parser.parse_args(argv)

    problems, summary, flaky = check_report(args.report, args.min_tests)
    _print_warnings(flaky)
    if flaky and args.summary:
        _append(args.summary, _summary(flaky))
    if args.output:
        _append(args.output, f"flaky={len(flaky)}\n")
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    print(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
