#!/usr/bin/env python3
r"""Build the body of the pull request comment that sums up the Semgrep results.

The script writes Markdown to a file and posts nothing. It reads the reduced report of the
scan job and the exit code of the scan. Only paths, line numbers, rule ids, severities and
confidence levels reach the comment, never a finding message or a line of code. These values
come from outside, so a path is stripped of what could end its code span, and what is shown
outside a code span keeps only the characters of a rule id. The workflow finds the comment to
update by the hidden marker on its first line. CI runs the script with the runner's own
python3 (3.12), so it stays free of newer syntax.

Usage::

    python3 scripts/ci/scan_summary.py --semgrep-report REPORT.json --semgrep-exit CODE \
        --run-url URL --output FILE

Exit status: 0 when the comment was written, 1 when it cannot be, 2 on bad arguments.
"""

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MARKER = "<!-- semgrep-summary -->"
PLATFORM_URL = "https://semgrep.dev/orgs/-/findings"
MAX_LISTED = 10
SEMGREP_SEVERITIES = ("critical", "error", "high", "warning", "medium", "low", "info")
# The list's order. A rule label and a platform level of the same weight share a rank.
LIST_RANKS = {"critical": 0, "error": 1, "high": 1, "warning": 2, "medium": 2, "low": 3, "info": 3}
CONFIDENCES = ("HIGH", "MEDIUM", "LOW")
# The errors by which Semgrep says it could only partly parse a file.
PARSE_ERRORS = (
    "PartialParsing",
    "Syntax error",
    "Lexical error",
    "Other syntax error",
    "AST builder error",
)


@dataclass(frozen=True)
class Finding:
    """One finding, already safe to put into Markdown."""

    path: str
    line: str
    rule: str
    severity: str
    confidence: str = "unknown"


@dataclass(frozen=True)
class SemgrepReport:
    """A usable reduced Semgrep report."""

    findings: list[Finding]
    partial: dict[str, list[tuple[int, int]]]
    other_errors: int


def _as_dict(value: object) -> dict[str, Any]:
    """Return a JSON object as it is and anything else as an empty one."""
    return value if isinstance(value, dict) else {}


def _clean_path(value: object) -> str:
    """Strip a path of backticks, backslashes and control characters, for a code span."""
    text = re.sub(r"[`\\\x00-\x1f\x7f]", "", value) if isinstance(value, str) else ""
    return text or "?"


def _token(value: object, fallback: str = "?") -> str:
    """Reduce a rule id or a label to characters that start no Markdown, HTML or mention."""
    text = re.sub(r"[^A-Za-z0-9._/-]", "", value) if isinstance(value, str) else ""
    return text or fallback


def _line(value: object) -> str:
    """Return a line number as text, or ``?`` when there is none."""
    return str(value) if type(value) is int else "?"


def _semgrep_finding(result: object) -> Finding:
    """Build a finding from one entry of the report's ``results``."""
    item = _as_dict(result)
    extra = _as_dict(item.get("extra"))
    return Finding(
        path=_clean_path(item.get("path")),
        line=_line(_as_dict(item.get("start")).get("line")),
        rule=_token(item.get("check_id")),
        severity=_token(extra.get("severity"), "unknown"),
        confidence=_token(extra.get("confidence"), "unknown"),
    )


def _line_ranges(value: object) -> list[tuple[int, int]]:
    """Return the well formed ``[first, last]`` pairs of a parse error."""
    return [
        (pair[0], pair[1])
        for pair in (value if isinstance(value, list) else [])
        if isinstance(pair, list) and len(pair) == 2 and all(type(n) is int for n in pair)
    ]


def read_semgrep(path: Path) -> SemgrepReport | None:
    """Read the reduced Semgrep report.

    :param path: The report file
    :return: The report, or None when it is missing, invalid or lacks either list
    """
    try:
        data = _as_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None
    results, errors = data.get("results"), data.get("errors")
    if not isinstance(results, list) or not isinstance(errors, list):
        return None

    partial: dict[str, set[tuple[int, int]]] = {}
    other = 0
    for error in errors:
        item = _as_dict(error)
        file = item.get("path")
        if isinstance(file, str) and file and item.get("type") in PARSE_ERRORS:
            partial.setdefault(file, set()).update(_line_ranges(item.get("lines")))
        else:
            other += 1
    return SemgrepReport(
        findings=[_semgrep_finding(result) for result in results],
        partial={file: sorted(partial[file]) for file in sorted(partial)},
        other_errors=other,
    )


def _rank(severity: str, order: tuple[str, ...]) -> tuple[int, str]:
    """Rank a severity by its place in ``order``, unknown ones last and by name."""
    key = severity.lower()
    return (order.index(key) if key in order else len(order)), key


def _severity_counts(findings: list[Finding], order: tuple[str, ...]) -> list[tuple[str, int]]:
    """Count the findings per severity label, in the order of :func:`_rank`."""
    counts = Counter(finding.severity.capitalize() for finding in findings)
    return sorted(counts.items(), key=lambda entry: _rank(entry[0], order))


def _breakdown(findings: list[Finding], order: tuple[str, ...]) -> list[str]:
    """Return the severities for the title: a bare label when all findings share one."""
    counts = _severity_counts(findings, order)
    if len(counts) == 1:
        return [counts[0][0]]
    return [f"{count} {label}" for label, count in counts]


def semgrep_title(report: SemgrepReport | None, exit_code: str) -> str:
    """Return Semgrep's part of the title.

    :param report: The report, None when there is none to read
    :param exit_code: The scan's exit code: 1 blocks, 0 does not, anything else is a failure
    """
    if report is None and exit_code != "1":
        return "Semgrep produced no result" if exit_code == "0" else "Semgrep scan failed"
    findings = report.findings if report else []
    notes = _breakdown(findings, SEMGREP_SEVERITIES)
    if report and (files := len(report.partial)):
        notes.append(f"{files} file{'s' if files > 1 else ''} only partly scanned")
    if report and (other := report.other_errors):
        notes.append(f"{other} other scan error{'s' if other > 1 else ''}")
    note = f" ({', '.join(notes)})" if notes else ""
    # Blocking is read from the exit code and never worked out from the findings, so the
    # platform's policy is not copied into this logic.
    if exit_code != "1":
        return f"Semgrep {len(findings)}{note}"
    if findings:
        return f"Semgrep {len(findings)}{note} blocks the merge"
    return f"Semgrep blocks the merge{note}"


def _severity_table(findings: list[Finding], order: tuple[str, ...]) -> str:
    """Render the count of findings per severity."""
    rows = [f"| {label} | {count} |" for label, count in _severity_counts(findings, order)]
    return "\n".join(["| Severity | Count |", "| --- | --- |", *rows])


def _list_rank(finding: Finding) -> tuple[int, int]:
    """Rank a finding by severity, then by confidence, unknown values last."""
    sure = finding.confidence
    return (
        LIST_RANKS.get(finding.severity.lower(), len(LIST_RANKS)),
        CONFIDENCES.index(sure) if sure in CONFIDENCES else len(CONFIDENCES),
    )


def _finding_list(findings: list[Finding], note: Callable[[Finding], str]) -> str:
    """List the most severe findings, each with its note in parentheses."""
    ranked = sorted(findings, key=_list_rank)
    lines = [f"- `{f.path}:{f.line}` {f.rule} ({note(f)})" for f in ranked[:MAX_LISTED]]
    if len(findings) > MAX_LISTED:
        lines.append(f"- ... and {len(findings) - MAX_LISTED} more")
    return "\n".join(lines)


def _partial_table(partial: dict[str, list[tuple[int, int]]]) -> str:
    """Render the files Semgrep could only partly parse, with their line ranges."""
    rows = ["| Not fully parsed | Lines |", "| --- | --- |"]
    for file, ranges in list(partial.items())[:MAX_LISTED]:
        text = ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in ranges) or "-"
        path = _clean_path(file).replace("|", "\\|")
        rows.append(f"| `{path}` | {text} |")
    if len(partial) > MAX_LISTED:
        rows.append(f"| ... and {len(partial) - MAX_LISTED} more | |")
    return "\n".join(rows)


def _semgrep_status(report: SemgrepReport | None, exit_code: str) -> str:
    """Return the sentence that stands where there is no severity table."""
    if report is None:
        if exit_code == "1":
            return (
                "The scan blocks the merge and left no report. "
                "The workflow run and the platform have the findings."
            )
        if exit_code == "0":
            return "The scan produced no result. The workflow run shows the reason."
        return "The scan failed, so it has no result. The workflow run shows the reason."
    if exit_code == "1":
        return (
            "The report lists no findings. "
            "The workflow run and the platform show why the scan blocks."
        )
    return "No new findings."


def semgrep_section(report: SemgrepReport | None, exit_code: str, run_url: str) -> str:
    """Render the Semgrep section, without its heading.

    :param report: The report, None when there is none to read
    :param exit_code: The scan's exit code
    :param run_url: The workflow run, linked for the details
    """
    findings = report.findings if report else []
    table = _severity_table(findings, SEMGREP_SEVERITIES) if findings else ""
    blocks = [table or _semgrep_status(report, exit_code)]
    if report and report.partial:
        blocks.append(_partial_table(report.partial))
        blocks.append(
            "Semgrep could not parse these lines, so no rule looked at them. The base commit "
            "is scanned too, so a range can refer to the file before this pull request."
        )
    if report and report.other_errors:
        blocks.append(f"Other scan errors: {report.other_errors}.")
    if findings:
        blocks.append(_finding_list(findings, lambda f: f"{f.severity}, confidence {f.confidence}"))
    blocks.append(f"[Workflow run]({run_url}) | [Findings on the platform]({PLATFORM_URL})")
    return "\n\n".join(blocks)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse the command line.

    :param argv: The command-line arguments, without the program name
    :raises SystemExit: With status 2 on a bad or missing argument
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--semgrep-report", type=Path, required=True, help="reduced report")
    parser.add_argument("--semgrep-exit", required=True, help="scan exit code, may be empty")
    parser.add_argument("--run-url", required=True, help="URL of the workflow run")
    parser.add_argument("--output", type=Path, required=True, help="Markdown file to write")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    """Write the comment body.

    :param argv: The command-line arguments, without the program name
    :return: The exit status, 1 when the output cannot be written
    """
    args = _parse_args(argv)
    # Without 0 or 1 the scan job stopped early, and a report found then can be an earlier
    # attempt's, so it is not read.
    report = read_semgrep(args.semgrep_report) if args.semgrep_exit in ("0", "1") else None
    body = "\n".join(
        [
            MARKER,
            f"### Security scan: {semgrep_title(report, args.semgrep_exit)}",
            "",
            "#### Semgrep",
            "",
            semgrep_section(report, args.semgrep_exit, args.run_url),
            "",
        ]
    )
    try:
        # A path from a report can hold a lone surrogate, which UTF-8 cannot encode.
        args.output.write_text(body, encoding="utf-8", errors="replace")
    except OSError as error:
        print(f"cannot write the comment: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
