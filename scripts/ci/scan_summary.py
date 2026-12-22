#!/usr/bin/env python3
r"""Build the body of the pull request comment that sums up the Semgrep, CodeQL and DAST results.

The script writes Markdown to a file and posts nothing. The Semgrep part comes from the reduced
report of the scan job and the exit code of the scan. The CodeQL part comes from the code
scanning API through ``gh``, which takes its token from ``GH_TOKEN``. The script asks again
until all three languages have reported for the head commit or the wait is over. It counts only
the alerts that the base branch and ``dev`` do not know yet. The DAST part, for a pull request
into ``dev``, comes from the checks API: the gate of the DAST job (``.github/dast/gate.py``)
prints its totals as a notice, which GitHub keeps as an annotation of the job. The script asks
again until that job is over or a wait of its own, started after CodeQL's, is over.

Of Semgrep and CodeQL only paths, line numbers, rule ids, severities and confidence levels reach
the comment, never a finding message or a line of code. These values come from outside, so a
path is stripped of what could end its code span, and what is shown outside a code span keeps
only the characters of a rule id. What the checks API says is just as untrusted: of DAST only
the names of the three scans as this file holds them, their counts and a link rebuilt from the
digits of the job's address reach the comment. The workflow finds the comment to update by the
hidden marker on its first line.
CI runs the script with the runner's own python3 (3.12), so it stays free of newer syntax.

Usage::

    python3 scripts/ci/scan_summary.py --semgrep-report REPORT.json --semgrep-exit CODE \
        --repo OWNER/NAME --pr N --head-sha SHA --base-ref BRANCH --run-url URL \
        --wait-seconds N --dast-wait-seconds N --output FILE

Exit status: 0 when the comment was written, 1 when it cannot be, 2 on bad arguments.
"""

import argparse
import json
import re
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MARKER = "<!-- semgrep-summary -->"
PLATFORM_URL = "https://semgrep.dev/orgs/-/findings"
MAX_LISTED = 10
POLL_SECONDS = 15
GH_TIMEOUT_SECONDS = 30
SEMGREP_SEVERITIES = ("critical", "error", "high", "warning", "medium", "low", "info")
# The list's order. A rule label and a platform level of the same weight share a rank.
LIST_RANKS = {
    "critical": 0,
    "error": 1,
    "high": 1,
    "warning": 2,
    "medium": 2,
    "low": 3,
    "info": 3,
    "note": 3,
}
CONFIDENCES = ("HIGH", "MEDIUM", "LOW")
# The errors by which Semgrep says it could only partly parse a file.
PARSE_ERRORS = (
    "PartialParsing",
    "Syntax error",
    "Lexical error",
    "Other syntax error",
    "AST builder error",
)
CODEQL_SECURITY_SEVERITIES = ("critical", "high", "medium", "low")
CODEQL_RULE_SEVERITIES = ("error", "warning", "note")
CODEQL_SEVERITIES = CODEQL_SECURITY_SEVERITIES + CODEQL_RULE_SEVERITIES
# The analyses of the default setup. Its languages are a repository setting, and one added there
# has to be added here.
CODEQL_CATEGORIES = ("/language:python", "/language:javascript-typescript", "/language:actions")
INTEGRATION_BRANCH = "dev"
# The check run of the DAST job, and the bare name of its caller job in the CI workflow, which
# is what a run has when an earlier job of CI did not pass and the call was skipped.
DAST_JOB_NAMES = ("DAST / DAST (Schemathesis + ZAP)", "DAST")
# The title and the form of the notice that the gate of the DAST job prints.
# No `rf` string here or in `_job_link`: Semgrep 1.182 cannot parse a file that has one beside a
# `type` statement.
DAST_NOTICE_TITLE = "DAST totals"
DAST_SCANS = (("schemathesis", "Schemathesis"), ("zap-api", "ZAP API"), ("zap-web", "ZAP web"))
DAST_TOTALS = re.compile(
    "; ".join(
        f"{tool} " + r"([0-9]{1,6}) ([0-9]{1,6}) (finished|incomplete)" for tool, _ in DAST_SCANS
    )
)
# The title part and the sentence of each state without totals.
DAST_STATES = {
    "late": (
        "DAST has not reported yet",
        "DAST had not finished for this commit when the comment was written.",
    ),
    "skipped": (
        "DAST not run",
        "DAST did not run, because an earlier job of the CI workflow did not pass.",
    ),
    "absent": ("DAST not run", f"DAST runs for pull requests into `{INTEGRATION_BRANCH}` only."),
    "unjudged": (
        "DAST produced no result",
        "The DAST job ended before its scans were judged, so there are no totals.",
    ),
    "unavailable": (
        "DAST results unavailable",
        "The DAST results could not be read from GitHub, so there are no totals here.",
    ),
}

type GhApi = Callable[[list[str]], str]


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


@dataclass(frozen=True)
class CodeQLResult:
    """What the API said about CodeQL for the head commit.

    ``state`` is ``done``, ``late`` (not all analyses are in), ``errored`` (an analysis
    failed) or ``unavailable`` (the API did not answer as expected). Only ``done`` has
    findings, the alerts that the pull request adds, and ``reason`` is for the workflow log.
    """

    state: str
    findings: list[Finding] = field(default_factory=list)
    reason: str = ""


@dataclass(frozen=True)
class DastScan:
    """The totals of one dynamic scan."""

    name: str
    blocking: int
    warnings: int
    finished: bool


@dataclass(frozen=True)
class DastResult:
    """What the checks API said about the DAST job of the head commit.

    ``state`` is ``done``, ``late`` (the job is not over), ``skipped``, ``absent`` (the base
    branch has no DAST), ``unjudged`` (the job left no totals) or ``unavailable`` (the API did
    not answer as expected). Only ``done`` has scans, ``succeeded`` says how the job itself
    ended, ``link`` is empty when there is none to show, and ``reason`` is for the workflow log.
    """

    state: str
    scans: list[DastScan] = field(default_factory=list)
    succeeded: bool = False
    link: str = ""
    reason: str = ""

    @property
    def blocking(self) -> int:
        """Count the blocking items of all scans."""
        return sum(scan.blocking for scan in self.scans)

    @property
    def not_passed_otherwise(self) -> bool:
        """Say whether the job did not pass although no scan has a blocking item."""
        return not self.succeeded and not self.blocking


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


def _objects(value: object) -> list[dict[str, Any]]:
    """Return a JSON list of objects.

    :raises ValueError: When the value is anything else
    """
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError("the answer is not a list of objects")
    return value


def run_gh(args: list[str]) -> str:
    """Call ``gh api`` with the token it finds in the environment.

    :param args: The arguments after ``gh api``
    :return: What the command printed
    :raises OSError: When ``gh`` cannot be started
    :raises subprocess.SubprocessError: When it fails or takes too long
    """
    done = subprocess.run(  # noqa: S603
        ["gh", "api", *args],  # noqa: S607
        capture_output=True,
        check=True,
        encoding="utf-8",
        timeout=GH_TIMEOUT_SECONDS,
    )
    return done.stdout


def _pages(gh: GhApi, url: str) -> list[object]:
    """Return all pages of an API listing.

    :raises ValueError: When the answer has another shape
    """
    pages: object = json.loads(gh(["--paginate", "--slurp", url]))
    if not isinstance(pages, list):
        raise ValueError("the answer is not a list of pages")
    return pages


def _failure_reason(error: Exception) -> str:
    """Return what went wrong with an API call, for the workflow log."""
    said = error.stderr if isinstance(error, subprocess.CalledProcessError) else None
    return str(said or error)


def _codeql_finding(alert: dict[str, Any]) -> Finding:
    """Build a finding from one code scanning alert."""
    rule = _as_dict(alert.get("rule"))
    location = _as_dict(_as_dict(alert.get("most_recent_instance")).get("location"))
    severity = rule.get("security_severity_level")
    if severity not in CODEQL_SECURITY_SEVERITIES:
        severity = rule.get("severity")
        if severity not in CODEQL_RULE_SEVERITIES:
            severity = "unknown"
    return Finding(
        path=_clean_path(location.get("path")),
        line=_line(location.get("start_line")),
        rule=_token(rule.get("id")),
        severity=str(severity),
    )


def _alerts(gh: GhApi, endpoint: str, query: str) -> list[dict[str, Any]]:
    """Return the CodeQL alerts of a query, each with its number.

    :raises ValueError: When the answer has another shape
    """
    url = f"{endpoint}/alerts?{query}&tool_name=CodeQL&per_page=100"
    alerts = [alert for page in _pages(gh, url) for alert in _objects(page)]
    if not all(type(alert.get("number")) is int for alert in alerts):
        raise ValueError("an alert has no number")
    return alerts


def _ask_codeql(gh: GhApi, repo: str, pr: int, head_sha: str, base_ref: str) -> CodeQLResult:
    """Ask the code scanning API once for the state of CodeQL on ``head_sha``."""
    endpoint = f"repos/{repo}/code-scanning"
    head_ref = f"refs/pull/{pr}/head"
    analyses_url = f"{endpoint}/analyses?ref={head_ref}&tool_name=CodeQL&per_page=100"
    try:
        listing = _objects(json.loads(gh([analyses_url])))
        # The API lists the newest analysis first.
        latest = [
            next((item for item in listing if item.get("category") == category), {})
            for category in CODEQL_CATEGORIES
        ]
        # A run started again after a newer push finds that push here and reports none of it.
        current = [item for item in latest if item.get("commit_sha") == head_sha]
        for item in current:
            if item.get("error"):
                return CodeQLResult("errored", reason=f"analysis error: {item['error']}")
        if len(current) < len(CODEQL_CATEGORIES):
            return CodeQLResult("late")
        alerts = _alerts(gh, endpoint, f"ref={head_ref}&state=open")
        # A known alert is shown to people with write access only, so the public comment omits it.
        # Known means in any state: one fixed on `dev` can still be open in what is deployed.
        known = {
            alert["number"]
            for branch in dict.fromkeys((base_ref, INTEGRATION_BRANCH))
            for alert in _alerts(gh, endpoint, f"ref=refs/heads/{branch}")
        }
        findings = [_codeql_finding(alert) for alert in alerts if alert["number"] not in known]
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return CodeQLResult("unavailable", reason=_failure_reason(error))
    return CodeQLResult("done", findings)


def _job_link(url: object, repo: str) -> str:
    """Rebuild the address of a job from its digits, or return an empty string for any other."""
    pattern = re.escape(f"https://github.com/{repo}/actions/runs/") + "([0-9]+)/job/([0-9]+)"
    match = re.fullmatch(pattern, url) if isinstance(url, str) else None
    return f"https://github.com/{repo}/actions/runs/{match[1]}/job/{match[2]}" if match else ""


def _dast_scans(notes: list[dict[str, Any]]) -> list[DastScan]:
    """Read the totals from the job's notices, none unless there is exactly one of the form."""
    if len(notes) != 1 or not isinstance(message := notes[0].get("message"), str):
        return []
    match = DAST_TOTALS.fullmatch(message)
    if match is None:
        return []
    values = match.groups()
    return [
        DastScan(name, int(values[at]), int(values[at + 1]), values[at + 2] == "finished")
        for at, (_, name) in zip(range(0, len(values), 3), DAST_SCANS, strict=True)
    ]


def _ask_dast(gh: GhApi, repo: str, head_sha: str, base_ref: str) -> DastResult:
    """Ask the checks API once for the state of the DAST job on ``head_sha``."""
    # The CI workflow runs the job for pull requests into `dev` only.
    if base_ref != INTEGRATION_BRANCH:
        return DastResult("absent")
    try:
        url = f"repos/{repo}/commits/{head_sha}/check-runs?filter=latest&per_page=100"
        runs = [
            run
            for page in _pages(gh, url)
            for run in _objects(_as_dict(page).get("check_runs"))
            if _as_dict(run.get("app")).get("slug") == "github-actions"
            and run.get("name") in DAST_JOB_NAMES
        ]
        if not all(type(run.get("id")) is int for run in runs):
            raise ValueError("a check run has no id")
        if not runs:
            return DastResult("late")
        run = max(runs, key=lambda item: item["id"])
        link = _job_link(run.get("html_url"), repo)
        if run.get("status") != "completed":
            return DastResult("late", link=link)
        if run.get("conclusion") == "skipped":
            return DastResult("skipped", link=link)
        url = f"repos/{repo}/check-runs/{run['id']}/annotations?per_page=100"
        notes = [
            note
            for page in _pages(gh, url)
            for note in _objects(page)
            if note.get("title") == DAST_NOTICE_TITLE
        ]
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return DastResult("unavailable", reason=_failure_reason(error))
    scans = _dast_scans(notes)
    if not scans:
        return DastResult("unjudged", link=link)
    return DastResult("done", scans, run.get("conclusion") == "success", link)


def _poll[R: CodeQLResult | DastResult](
    ask: Callable[[], R],
    final_states: tuple[str, ...],
    wait_seconds: int,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> R:
    """Ask until the state is final or the wait is over, every ``POLL_SECONDS``.

    :param ask: Asks once
    :param final_states: The states that end the wait at once
    :param wait_seconds: How long to keep asking, 0 to ask once
    :param clock: A monotonic clock in seconds
    :param sleep: Waits the given number of seconds
    :return: The last answer, at the latest the one given at the deadline
    """
    deadline = clock() + wait_seconds
    while True:
        result = ask()
        left = deadline - clock()
        if result.state in final_states or left <= 0:
            return result
        sleep(min(POLL_SECONDS, left))


def poll_codeql(
    gh: GhApi,
    repo: str,
    pr: int,
    head_sha: str,
    base_ref: str,
    wait_seconds: int,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> CodeQLResult:
    """Ask for the CodeQL result until it is final or the wait is over.

    A result or a failed analysis is final. A late analysis or a failed call is asked again
    every ``POLL_SECONDS``, a last time at the deadline, and the last answer counts.

    :param base_ref: The branch the pull request merges into
    :param wait_seconds: How long to keep asking, 0 to ask once
    :param clock: A monotonic clock in seconds
    :param sleep: Waits the given number of seconds
    :return: The last answer
    """
    return _poll(
        lambda: _ask_codeql(gh, repo, pr, head_sha, base_ref),
        ("done", "errored"),
        wait_seconds,
        clock,
        sleep,
    )


def codeql_title(result: CodeQLResult) -> str:
    """Return CodeQL's part of the title."""
    if result.state == "late":
        return "CodeQL has not reported yet"
    if result.state != "done":
        return "CodeQL results unavailable"
    notes = _breakdown(result.findings, CODEQL_SEVERITIES)
    note = f" ({', '.join(notes)})" if notes else ""
    return f"CodeQL {len(result.findings)}{note}"


def codeql_section(result: CodeQLResult, repo: str, pr: int) -> str:
    """Render the CodeQL section, without its heading.

    :param result: The state of CodeQL
    :param repo: ``owner/name``, for the link to the alerts
    :param pr: The pull request number
    """
    if result.state == "late":
        blocks = ["CodeQL had not finished for this commit when the comment was written."]
    elif result.state == "errored":
        blocks = ["A CodeQL analysis of this commit ended with an error, so there is no result."]
    elif result.state == "unavailable":
        blocks = ["The CodeQL results could not be read from GitHub, so there is no count here."]
    elif not result.findings:
        blocks = ["No new alerts."]
    else:
        blocks = [
            _severity_table(result.findings, CODEQL_SEVERITIES),
            _finding_list(result.findings, lambda f: f.severity.capitalize()),
        ]
    blocks.append(
        f"[Alerts of this pull request](https://github.com/{repo}/security/code-scanning"
        f"?query=is%3Aopen+tool%3ACodeQL+pr%3A{pr})"
    )
    return "\n\n".join(blocks)


def dast_title(result: DastResult) -> str:
    """Return DAST's part of the title."""
    if result.state != "done":
        return DAST_STATES[result.state][0]
    notes = []
    if unfinished := sum(not scan.finished for scan in result.scans):
        notes.append(f"{unfinished} scan{'s' if unfinished > 1 else ''} incomplete")
    if result.not_passed_otherwise:
        notes.append("job did not pass")
    note = f" ({', '.join(notes)})" if notes else ""
    return f"DAST {result.blocking} blocking{note}"


def dast_section(result: DastResult) -> str:
    """Render the DAST section, without its heading.

    :param result: The state of DAST
    """
    if result.state == "done":
        rows = [f"| {scan.name} | {scan.blocking} | {scan.warnings} |" for scan in result.scans]
        blocks = ["\n".join(["| Scan | Blocking | Warnings |", "| --- | --- | --- |", *rows])]
        if unfinished := [scan.name for scan in result.scans if not scan.finished]:
            names = ", ".join(unfinished)
            blocks.append(f"Not finished, which adds one blocking item each: {names}.")
        if result.not_passed_otherwise:
            blocks.append(
                "No scan has a blocking item, but the DAST job did not pass. The run shows why."
            )
    else:
        blocks = [DAST_STATES[result.state][1]]
    if result.link:
        blocks.append(f"[Workflow run]({result.link})")
    return "\n\n".join(blocks)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse the command line and reject values that would ask the API something else.

    :param argv: The command-line arguments, without the program name
    :raises SystemExit: With status 2 on a bad or missing argument
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--semgrep-report", type=Path, required=True, help="reduced report")
    parser.add_argument("--semgrep-exit", required=True, help="scan exit code, may be empty")
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--pr", type=int, required=True, help="pull request number")
    parser.add_argument("--head-sha", required=True, help="full sha of the head commit")
    parser.add_argument("--base-ref", required=True, help="name of the base branch")
    parser.add_argument("--wait-seconds", type=int, required=True, help="how long to await CodeQL")
    parser.add_argument(
        "--dast-wait-seconds", type=int, required=True, help="how long to await DAST"
    )
    parser.add_argument("--run-url", required=True, help="URL of the workflow run")
    parser.add_argument("--output", type=Path, required=True, help="Markdown file to write")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo):
        parser.error("--repo must be owner/name")
    if args.pr < 1:
        parser.error("--pr must be a positive integer")
    if not re.fullmatch(r"[0-9a-f]{40}", args.head_sha):
        parser.error("--head-sha must be a full commit sha")
    # The name goes into the query of an API call.
    if not re.fullmatch(r"[A-Za-z0-9._][A-Za-z0-9._/-]*", args.base_ref) or ".." in args.base_ref:
        parser.error("--base-ref must be a branch name")
    if args.wait_seconds < 0:
        parser.error("--wait-seconds must not be negative")
    if args.dast_wait_seconds < 0:
        parser.error("--dast-wait-seconds must not be negative")
    return args


def main(
    argv: list[str],
    gh: GhApi = run_gh,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Write the comment body.

    :param argv: The command-line arguments, without the program name
    :param gh: The ``gh api`` call
    :param clock: A monotonic clock in seconds
    :param sleep: Waits the given number of seconds
    :return: The exit status, 1 when the output cannot be written
    """
    args = _parse_args(argv)
    # Without 0 or 1 the scan job stopped early, and a report found then can be an earlier
    # attempt's, so it is not read.
    report = read_semgrep(args.semgrep_report) if args.semgrep_exit in ("0", "1") else None
    codeql = poll_codeql(
        gh,
        args.repo,
        args.pr,
        args.head_sha,
        args.base_ref,
        args.wait_seconds,
        clock=clock,
        sleep=sleep,
    )
    # A late job or a failed call is asked again, every other answer is final. This wait starts
    # after CodeQL's.
    dast = _poll(
        lambda: _ask_dast(gh, args.repo, args.head_sha, args.base_ref),
        ("done", "skipped", "absent", "unjudged"),
        args.dast_wait_seconds,
        clock=clock,
        sleep=sleep,
    )
    for scanner, reason in (("CodeQL", codeql.reason), ("DAST", dast.reason)):
        if reason:
            # One line, so that nothing in the reason can start a workflow command of its own.
            print(f"::warning::{scanner}: {' '.join(reason.split())}")
    parts = (semgrep_title(report, args.semgrep_exit), codeql_title(codeql), dast_title(dast))
    title = ", ".join(parts)
    body = "\n".join(
        [
            MARKER,
            f"### Security scan: {title}",
            "",
            # No code span, so that GitHub links the hash.
            f"Head commit: {args.head_sha[:7]}",
            "",
            "#### Semgrep",
            "",
            semgrep_section(report, args.semgrep_exit, args.run_url),
            "",
            "#### CodeQL",
            "",
            codeql_section(codeql, args.repo, args.pr),
            "",
            "#### DAST",
            "",
            dast_section(dast),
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
