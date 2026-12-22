"""Unit tests for the scan summary comment: every state of Semgrep, CodeQL and DAST."""

import importlib.util
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[4]
RUN_URL = "https://github.com/owner/name/actions/runs/1"
SEMGREP_LINKS = (
    f"[Workflow run]({RUN_URL}) | [Findings on the platform](https://semgrep.dev/orgs/-/findings)"
)
HOSTILE_PATH = "a`b\\c\n|d<!-- x -->@octocat.py"
HOSTILE_TOKEN = "r`ule\n|<!-- x -->@octocat [a](http://e)"
HEAD = "a" * 40
CATEGORIES = ("/language:python", "/language:javascript-typescript", "/language:actions")
CODEQL_LINK = (
    "[Alerts of this pull request](https://github.com/owner/name/security/code-scanning"
    "?query=is%3Aopen+tool%3ACodeQL+pr%3A7)"
)
API_FAILURE = subprocess.CalledProcessError(
    1, ["gh"], stderr="gh: Resource not accessible by integration\n(HTTP 403)\n"
)
NOTE = (
    "Semgrep could not parse these lines, so no rule looked at them. The base commit is "
    "scanned too, so a range can refer to the file before this pull request."
)
JOB_NAME = "DAST / DAST (Schemathesis + ZAP)"
JOB_URL = "https://github.com/owner/name/actions/runs/5/job/6"
JOB_LINK = f"[Workflow run]({JOB_URL})"
CLEAN = "schemathesis 0 0 finished; zap-api 0 0 finished; zap-web 0 0 finished"
FOUND = "schemathesis 2 25 finished; zap-api 0 12 finished; zap-web 1 3 finished"
UNJUDGED = "The DAST job ended before its scans were judged, so there are no totals."


def _load(name: str, path: str) -> ModuleType:
    """Import a script by path, since its folder is not a package."""
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


scan = _load("scan_summary", "scripts/ci/scan_summary.py")


def _run(**changes: object) -> dict[str, Any]:
    """Build the check run of a DAST job that passed."""
    run = {"id": 6, "name": JOB_NAME, "status": "completed", "conclusion": "success"}
    return run | {"app": {"slug": "github-actions"}, "html_url": JOB_URL} | changes


def _runs(*runs: object) -> list[object]:
    """Build the paginated answer of the check runs, on one page."""
    return [{"check_runs": list(runs)}]


def _note(message: object, title: str = "DAST totals") -> dict[str, Any]:
    """Build one annotation of a job."""
    return {"title": title, "message": message}


def _table(*rows: tuple[int, int]) -> str:
    """Render the DAST table for the blocking items and warnings of the three scans."""
    lines = ["| Scan | Blocking | Warnings |", "| --- | --- | --- |"]
    names = ("Schemathesis", "ZAP API", "ZAP web")
    lines += [f"| {n} | {b} | {w} |" for n, (b, w) in zip(names, rows, strict=True)]
    return "\n".join(lines)


def _finding(
    severity: str = "ERROR",
    path: str = "api/x.py",
    line: object = 3,
    rule: str = "python.rule",
    confidence: str | None = "HIGH",
) -> dict[str, Any]:
    """Build one result of the reduced Semgrep report."""
    extra = {"severity": severity, "confidence": confidence}
    return {"path": path, "start": {"line": line}, "check_id": rule, "extra": extra}


def _parse_error(path: str | None, lines: list[Any], kind: str = "PartialParsing") -> object:
    """Build one error of the reduced Semgrep report."""
    return {"path": path, "type": kind, "lines": lines}


def _semgrep(results: Sequence[object] = (), errors: Sequence[object] = ()) -> dict[str, Any]:
    """Build a usable reduced Semgrep report."""
    return {"results": list(results), "errors": list(errors)}


class _Gh:
    """Stand in for ``gh api``: hand out the queued answers, repeating the last one.

    An answer that is an exception is raised, a string is returned as it is, and anything
    else is returned as JSON. ``alerts`` are those of the pull request's head, ``branches``
    holds the answer for each branch that has alerts of its own. ``runs`` and ``notes`` are
    the paginated check runs of the head and annotations of the DAST job, clean by default.
    """

    def __init__(
        self,
        analyses: Sequence[object],
        alerts: Sequence[object] = ([[]],),
        branches: dict[str, object] | None = None,
        runs: Sequence[object] = (_runs(_run()),),
        notes: Sequence[object] = ([[_note(CLEAN)]],),
    ) -> None:
        self._queues = {"analyses": list(analyses), "alerts": list(alerts)}
        self._queues |= {"check-runs": list(runs), "annotations": list(notes)}
        self._branches = branches or {}
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        if branch := re.search(r"ref=refs/heads/([^&]+)", args[-1]):
            answer = self._branches.get(branch[1], [[]])
        else:
            kind = re.search(r"(analyses|alerts|check-runs|annotations)\?", args[-1])
            assert kind
            queue = self._queues[kind[1]]
            answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer)

    def codeql_calls(self) -> list[list[str]]:
        return [call for call in self.calls if "/code-scanning/" in call[-1]]

    def dast_calls(self) -> list[list[str]]:
        return [call for call in self.calls if "/check-runs" in call[-1]]


class _Clock:
    """A clock that only moves when something sleeps on it."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _analyses(count: int = 3, sha: str = HEAD, error: str = "") -> list[dict[str, str]]:
    """Build the analyses of the first ``count`` categories for one commit."""
    return [{"category": c, "commit_sha": sha, "error": error} for c in CATEGORIES[:count]]


def _alert(
    security: str | None = "high",
    severity: str = "error",
    rule: str = "js/xss",
    path: str = "frontend/x.ts",
    line: int = 15,
    number: int = 1,
) -> dict[str, Any]:
    """Build one code scanning alert."""
    location = {"path": path, "start_line": line}
    return {
        "number": number,
        "rule": {"id": rule, "severity": severity, "security_severity_level": security},
        "most_recent_instance": {"location": location, "message": {"text": "SECRET MESSAGE"}},
    }


def _arguments(tmp_path: Path, **changes: str) -> list[str]:
    """Build the command line, with any option replaced by name (``semgrep_exit="1"``)."""
    values = {
        "semgrep_report": str(tmp_path / "semgrep-summary.json"),
        "semgrep_exit": "0",
        "repo": "owner/name",
        "pr": "7",
        "head_sha": HEAD,
        "base_ref": "dev",
        "wait_seconds": "0",
        "dast_wait_seconds": "0",
        "run_url": RUN_URL,
        "output": str(tmp_path / "comment.md"),
    }
    values.update(changes)
    return [part for key, value in values.items() for part in (f"--{key.replace('_', '-')}", value)]


def _comment(
    tmp_path: Path,
    report: object = None,
    gh: _Gh | None = None,
    clock: _Clock | None = None,
    **changes: str,
) -> str:
    """Run ``main`` on a report (an object, the raw text, or None for no file)."""
    if report is not None:
        text = report if isinstance(report, str) else json.dumps(report)
        (tmp_path / "semgrep-summary.json").write_text(text, encoding="utf-8")
    gh, clock = gh or _Gh([_analyses()]), clock or _Clock()
    assert scan.main(_arguments(tmp_path, **changes), gh=gh, clock=clock, sleep=clock.sleep) == 0
    return (tmp_path / "comment.md").read_text(encoding="utf-8")


def _title(comment: str, codeql: str = "CodeQL 0", dast: str = "DAST 0 blocking") -> str:
    """Return Semgrep's part of the title, after checking the prefix and the other parts."""
    line, rest = comment.splitlines()[1], f", {codeql}, {dast}"
    assert line.startswith("### Security scan: ") and line.endswith(rest), line
    return line.removeprefix("### Security scan: ").removesuffix(rest)


def _section(comment: str, name: str) -> str:
    """Return the body of the ``#### name`` section."""
    return comment.split(f"#### {name}\n\n", 1)[1].split("\n\n#### ", 1)[0].rstrip("\n")


def test_clean_run_is_written_in_full(tmp_path: Path) -> None:
    """With nothing found the comment is the marker, a zero and the links."""
    # GIVEN a usable empty report

    # WHEN
    comment = _comment(tmp_path, _semgrep())

    # THEN
    assert comment == (
        "<!-- semgrep-summary -->\n### Security scan: Semgrep 0, CodeQL 0, DAST 0 blocking\n\n"
        "Head commit: aaaaaaa\n\n"
        f"#### Semgrep\n\nNo new findings.\n\n{SEMGREP_LINKS}\n\n"
        f"#### CodeQL\n\nNo new alerts.\n\n{CODEQL_LINK}\n\n"
        f"#### DAST\n\n{_table((0, 0), (0, 0), (0, 0))}\n\n{JOB_LINK}\n"
    )


@pytest.mark.parametrize(
    ("severities", "partial", "other", "exit_code", "title"),
    [
        (["ERROR"], 0, 0, "0", "1 (Error)"),
        (["ERROR"] * 3, 0, 0, "0", "3 (Error)"),
        (["WARNING", "ERROR", "WARNING"], 0, 0, "0", "3 (1 Error, 2 Warning)"),
        ([], 1, 2, "0", "0 (1 file only partly scanned, 2 other scan errors)"),
        (["ERROR"], 2, 1, "0", "1 (Error, 2 files only partly scanned, 1 other scan error)"),
        (["ERROR"], 0, 0, "1", "1 (Error) blocks the merge"),
        ([], 1, 0, "1", "blocks the merge (1 file only partly scanned)"),
    ],
)
def test_semgrep_title(
    tmp_path: Path, severities: list[str], partial: int, other: int, exit_code: str, title: str
) -> None:
    """The title gives the count, the severities, the scan notes and whether it blocks."""
    # GIVEN
    errors = [_parse_error(f"f{index}.py", [[1, 1]]) for index in range(partial)]
    errors += [_parse_error(None, [], kind="Rule parse error")] * other
    report = _semgrep([_finding(severity) for severity in severities], errors)

    # WHEN
    comment = _comment(tmp_path, report, semgrep_exit=exit_code)

    # THEN
    assert _title(comment) == f"Semgrep {title}"


NO_RESULT = "The scan produced no result. The workflow run shows the reason."
FAILED = "The scan failed, so it has no result. The workflow run shows the reason."
NO_REPORT = (
    "The scan blocks the merge and left no report. "
    "The workflow run and the platform have the findings."
)
NONE_LISTED = (
    "The report lists no findings. The workflow run and the platform show why the scan blocks."
)
STALE = {"results": [{"path": "stale.py"}], "errors": []}


@pytest.mark.parametrize(
    ("report", "exit_code", "title", "sentence"),
    [
        (None, "0", "Semgrep produced no result", NO_RESULT),
        ("not json", "0", "Semgrep produced no result", NO_RESULT),
        ("[]", "0", "Semgrep produced no result", NO_RESULT),
        (None, "1", "Semgrep blocks the merge", NO_REPORT),
        ({"results": []}, "0", "Semgrep produced no result", NO_RESULT),
        ({"results": [], "errors": []}, "1", "Semgrep blocks the merge", NONE_LISTED),
        (STALE, "", "Semgrep scan failed", FAILED),
        (STALE, "2", "Semgrep scan failed", FAILED),
    ],
)
def test_semgrep_without_listed_findings(
    tmp_path: Path, report: object, exit_code: str, title: str, sentence: str
) -> None:
    """A scan with nothing to list says why, and a failed scan's report is not read."""
    # WHEN
    comment = _comment(tmp_path, report, semgrep_exit=exit_code)

    # THEN
    assert _title(comment) == title
    assert _section(comment, "Semgrep") == f"{sentence}\n\n{SEMGREP_LINKS}"


def test_semgrep_list_goes_by_severity_confidence_then_report_order(tmp_path: Path) -> None:
    """The table keeps one row per label; the list mixes labels of the same weight."""
    # GIVEN every label, in an order the list has to change
    labels = [
        ("NEW_LEVEL", "HIGH"),
        ("INFO", "LOW"),
        ("INFO", "HIGH"),
        ("LOW", "HIGH"),
        ("MEDIUM", "MEDIUM"),
        ("WARNING", None),
        ("WARNING", "MEDIUM"),
        ("HIGH", "LOW"),
        ("ERROR", "LOW"),
        ("CRITICAL", None),
    ]
    findings = [_finding(s, line=n, confidence=c) for n, (s, c) in enumerate(labels)]

    # WHEN
    section = _section(_comment(tmp_path, _semgrep(findings)), "Semgrep")

    # THEN
    assert section.startswith(
        "| Severity | Count |\n| --- | --- |\n| Critical | 1 |\n| Error | 1 |\n| High | 1 |\n"
        "| Warning | 2 |\n| Medium | 1 |\n| Low | 1 |\n| Info | 2 |\n| New_level | 1 |\n\n"
    )
    assert re.findall(r"api/x.py:(\d+)`", section) == list("9784652310")


@pytest.mark.parametrize(
    ("common", "unsure", "rare", "sure"),
    [
        ("ERROR", "LOW", "HIGH", "HIGH"),
        ("HIGH", "LOW", "ERROR", "HIGH"),
        ("WARNING", "LOW", "MEDIUM", "HIGH"),
        ("MEDIUM", "LOW", "WARNING", "HIGH"),
        ("INFO", "LOW", "LOW", "HIGH"),
        ("LOW", "LOW", "INFO", "HIGH"),
        ("ERROR", "MEDIUM", "ERROR", "HIGH"),
        ("ERROR", "LOW", "ERROR", "MEDIUM"),
        ("ERROR", None, "ERROR", "LOW"),
    ],
)
def test_semgrep_sure_finding_of_the_same_weight_is_listed_first(
    tmp_path: Path, common: str, unsure: str | None, rare: str, sure: str
) -> None:
    """Ten less sure findings of one label do not push out a surer one of its equal."""
    # GIVEN
    findings = [_finding(common, confidence=unsure) for _ in range(10)]
    findings.append(_finding(rare, "late.py", confidence=sure))

    # WHEN
    section = _section(_comment(tmp_path, _semgrep(findings)), "Semgrep")

    # THEN
    assert section.split("\n- ")[1].startswith("`late.py:3`")


@pytest.mark.parametrize(("count", "more"), [(10, []), (12, ["- ... and 2", "| ... and 2"])])
def test_semgrep_lists_stop_at_ten(tmp_path: Path, count: int, more: list[str]) -> None:
    """Both lists keep their first ten entries and count the rest only when there is one."""
    # GIVEN
    findings = [_finding(line=n) for n in range(count)]
    errors = [_parse_error(f"f{n}.py", [[1, 1]]) for n in range(10, 10 + count)]

    # WHEN
    section = _section(_comment(tmp_path, _semgrep(findings, errors)), "Semgrep")

    # THEN
    assert re.findall(r"api/x.py:(\d+)`", section) == [str(n) for n in range(10)]
    assert re.findall(r"`f(\d+).py`", section) == [str(n) for n in range(10, 20)]
    assert re.findall(r"[-|] \.\.\. and \d+", section) == more[::-1]


@pytest.mark.parametrize(("exit_code", "blocks"), [("0", ""), ("1", " blocks the merge")])
def test_semgrep_section_holds_findings_and_scan_errors(
    tmp_path: Path, exit_code: str, blocks: str
) -> None:
    """Findings, partly parsed files and other errors come in one order, blocking or not."""
    # GIVEN
    errors = [_parse_error("a.py", [[1, 2]]), _parse_error(None, [], "Rule parse error")]

    # WHEN
    comment = _comment(tmp_path, _semgrep([_finding()], errors), semgrep_exit=exit_code)

    # THEN
    notes = "Error, 1 file only partly scanned, 1 other scan error"
    assert _title(comment) == f"Semgrep 1 ({notes}){blocks}"
    assert _section(comment, "Semgrep") == (
        "| Severity | Count |\n| --- | --- |\n| Error | 1 |\n\n"
        "| Not fully parsed | Lines |\n| --- | --- |\n| `a.py` | 1-2 |\n\n"
        f"{NOTE}\n\nOther scan errors: 1.\n\n"
        f"- `api/x.py:3` python.rule (ERROR, confidence HIGH)\n\n{SEMGREP_LINKS}"
    )


def test_semgrep_parse_errors_are_grouped_by_file(tmp_path: Path) -> None:
    """Each kind of parse error gives its file one row; anything else is another error."""
    # GIVEN
    report = _semgrep(
        errors=[
            _parse_error("b.py", [[7, 9]]),
            _parse_error("a.py", [[4, 4], [1, 3]], "Syntax error"),
            _parse_error("a.py", [[4, 4]]),
            _parse_error("c.py", [[1], ["1", "2"], [True, 2], [1.0, 2], None], "Lexical error"),
            _parse_error("d.py", [], "Other syntax error"),
            _parse_error("e.py", [[2, 2]], "AST builder error"),
            _parse_error("f.py", [], "Timeout"),
            _parse_error("", []),
            None,
            "x",
        ]
    )

    # WHEN
    section = _section(_comment(tmp_path, report), "Semgrep")

    # THEN
    assert section == (
        "No new findings.\n\n"
        "| Not fully parsed | Lines |\n| --- | --- |\n"
        "| `a.py` | 1-3, 4 |\n| `b.py` | 7-9 |\n| `c.py` | - |\n| `d.py` | - |\n| `e.py` | 2 |\n\n"
        f"{NOTE}\n\nOther scan errors: 4.\n\n{SEMGREP_LINKS}"
    )


def test_semgrep_odd_and_hostile_values_stay_inert(tmp_path: Path) -> None:
    """Odd fields still count; paths stay in their code span, the rest loses all Markdown."""
    # GIVEN missing and wrongly typed fields, a lone surrogate and Markdown in every value
    odd = {"path": 5, "start": [], "check_id": None, "extra": {"severity": None}}
    hostile = _finding(HOSTILE_TOKEN, HOSTILE_PATH, 1, HOSTILE_TOKEN, HOSTILE_TOKEN)
    findings = [None, {}, "x", odd, hostile, _finding(path="a\ud800.py")]
    findings += [_finding(line=True), _finding(line=1.5)]

    # WHEN
    comment = _comment(tmp_path, _semgrep(findings, [_parse_error(HOSTILE_PATH, [[1, 1]])]))

    # THEN
    token = "rule--x--octocatahttp//e"
    assert comment.count("- `?:?` ? (unknown, confidence unknown)") == 4
    assert comment.count("- `api/x.py:?` python.rule") == 2
    assert "- `a?.py:3`" in comment
    assert f"- `abc|d<!-- x -->@octocat.py:1` {token} ({token}, confidence {token})" in comment
    assert "| `abc\\|d<!-- x -->@octocat.py` | 1 |" in comment
    assert f"| {token.capitalize()} | 1 |" in comment


@pytest.mark.parametrize(
    "option",
    [
        "semgrep-report",
        "semgrep-exit",
        "run-url",
        "output",
        "repo",
        "pr",
        "head-sha",
        "base-ref",
        "wait-seconds",
        "dast-wait-seconds",
    ],
)
def test_missing_argument_exits_with_status_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], option: str
) -> None:
    """Every option is required."""
    # GIVEN the command line without one option and its value
    args = _arguments(tmp_path)
    at = args.index(f"--{option}")

    # WHEN
    with pytest.raises(SystemExit) as stop:
        scan.main(args[:at] + args[at + 2 :], gh=_Gh([_analyses()]))

    # THEN
    assert stop.value.code == 2
    assert f"required: --{option}" in capsys.readouterr().err


def test_workflow_posts_what_the_script_builds_with_the_least_rights() -> None:
    """The posting job looks for the script's marker, only it may write, the script reads the
    downloaded report, gets the pull request's own values and ends within the job's time."""
    # GIVEN
    yaml = pytest.importorskip("yaml", reason="the docs extra supplies PyYAML")
    workflow = (ROOT / ".github" / "workflows" / "semgrep.yml").read_text(encoding="utf-8")
    settings = yaml.safe_load(workflow)
    jobs = settings["jobs"].values()
    runs = [(job, step) for job in jobs for step in job["steps"] if "run" in step]

    # WHEN
    [(build, script)] = [(j, s) for j, s in runs if "scripts/ci/scan_summary.py" in s["run"]]
    [(post, poster)] = [(j, s) for j, s in runs if "/comments" in s["run"]]
    [fetch] = [s for s in build["steps"] if "download-artifact" in s.get("uses", "")]

    # THEN
    assert re.findall(r"marker='([^']*)'", poster["run"]) == [scan.MARKER]
    rights = {"contents": "read", "security-events": "read", "checks": "read"}
    assert build["permissions"] == rights
    assert post["permissions"] == {"pull-requests": "write"}
    assert not any("actions/checkout" in step.get("uses", "") for step in post["steps"])
    assert settings["permissions"] == {"contents": "read"}
    assert [job for job in jobs if "permissions" in job] == [build, post]
    assert fetch["with"]["path"].startswith("${{ runner.temp }}/")
    assert script["env"]["REPORT"] == f"{fetch['with']['path']}/semgrep-summary.json"
    assert '--semgrep-report "$REPORT"' in script["run"]
    values = {
        "GH_TOKEN": "${{ github.token }}",
        "REPO": "${{ github.repository }}",
        "PR_NUMBER": "${{ github.event.pull_request.number }}",
        "HEAD_SHA": "${{ github.event.pull_request.head.sha }}",
        "BASE_REF": "${{ github.event.pull_request.base.ref }}",
    }
    assert {name: script["env"][name] for name in values} == values
    for option in ('--repo "$REPO"', '--pr "$PR_NUMBER"', '--head-sha "$HEAD_SHA"'):
        assert option in script["run"]
    assert '--base-ref "$BASE_REF"' in script["run"]
    [wait] = re.findall(r"--wait-seconds (\d+)", script["run"])
    [dast_wait] = re.findall(r"--dast-wait-seconds (\d+)", script["run"])
    assert int(wait) >= 120
    assert int(dast_wait) >= 600
    assert int(wait) + int(dast_wait) <= build["timeout-minutes"] * 60 - 120
    # The script finds the DAST job by the names the two CI workflows give it.
    caller, called = (
        yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))
        for name in ("ci.yml", "dast.yml")
    )
    outer, inner = caller["jobs"]["dast"]["name"], called["jobs"]["dast"]["name"]
    assert (f"{outer} / {inner}", outer) == scan.DAST_JOB_NAMES


def test_unwritable_output_exits_with_status_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A comment that cannot be written fails the step and says why."""
    # WHEN the output lies in a directory that does not exist
    args = _arguments(tmp_path, output=str(tmp_path / "missing" / "comment.md"))
    status = scan.main(args, gh=_Gh([_analyses()]))

    # THEN
    assert status == 1
    assert "cannot write" in capsys.readouterr().err


@pytest.mark.parametrize(("step", "order"), [(1, "6452301"), (-1, "0123456")])
def test_codeql_list_ranks_rule_severities_with_security_ones(
    tmp_path: Path, step: int, order: str
) -> None:
    """Error ranks with high, warning with medium, note with low; ties keep report order."""
    # GIVEN
    levels = [
        (None, "note"),
        ("low", "note"),
        (None, "warning"),
        ("medium", "error"),
        (None, "error"),
        ("high", "error"),
        ("critical", "error"),
    ]
    alerts = [_alert(s, level, line=n) for n, (s, level) in enumerate(levels[::step])]

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=_Gh([_analyses()], [[alerts]]))

    # THEN
    assert re.findall(r"x.ts:(\d+)`", comment) == list(order)


@pytest.mark.parametrize(
    ("alerts", "title"),
    [
        ([_alert()], "1 (High)"),
        ([_alert()] * 3, "3 (High)"),
        ([_alert("medium"), _alert(), _alert("medium")], "3 (1 High, 2 Medium)"),
        (
            [_alert(None, level) for level in ("note", "warning", "error")]
            + [_alert(level) for level in ("low", "medium", "high", "critical")],
            "7 (1 Critical, 1 High, 1 Medium, 1 Low, 1 Error, 1 Warning, 1 Note)",
        ),
        ([_alert(None, "none"), _alert("<b>", "@x")], "2 (Unknown)"),
    ],
)
def test_codeql_title(tmp_path: Path, alerts: list[dict[str, Any]], title: str) -> None:
    """The title counts the alerts by security severity, else by rule severity."""
    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=_Gh([_analyses()], [[alerts]]))

    # THEN
    assert _title(comment, f"CodeQL {title}") == "Semgrep 0"


def test_codeql_alerts_of_all_pages_are_listed_most_severe_first(tmp_path: Path) -> None:
    """Alerts of every page are counted and ordered, ten are listed, messages are left out."""
    # GIVEN ten notes on the first page and two worse alerts on the second
    notes = [_alert(None, "note", line=index) for index in range(10)]
    worse = [
        _alert("medium", rule="js/one", path="a.ts", line=1),
        _alert("critical", rule="py/two", path="b.py", line=2),
    ]
    gh = _Gh([_analyses()], [[notes, worse]])

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh)

    # THEN
    listed = "".join(f"- `frontend/x.ts:{index}` js/xss (Note)\n" for index in range(8))
    assert _section(comment, "CodeQL") == (
        "| Severity | Count |\n| --- | --- |\n| Critical | 1 |\n| Medium | 1 |\n| Note | 10 |\n\n"
        "- `b.py:2` py/two (Critical)\n- `a.ts:1` js/one (Medium)\n"
        f"{listed}- ... and 2 more\n\n{CODEQL_LINK}"
    )
    assert "SECRET MESSAGE" not in comment
    api, query = "repos/owner/name/code-scanning", "tool_name=CodeQL&per_page=100"
    checks = f"commits/{HEAD}/check-runs?filter=latest&per_page=100"
    assert gh.calls == [
        [f"{api}/analyses?ref=refs/pull/7/head&{query}"],
        ["--paginate", "--slurp", f"{api}/alerts?ref=refs/pull/7/head&state=open&{query}"],
        ["--paginate", "--slurp", f"{api}/alerts?ref=refs/heads/dev&{query}"],
        ["--paginate", "--slurp", f"repos/owner/name/{checks}"],
        ["--paginate", "--slurp", "repos/owner/name/check-runs/6/annotations?per_page=100"],
    ]


@pytest.mark.parametrize("base", ["prod", "release/1.0_a-b"])
def test_codeql_counts_only_the_alerts_the_pull_request_adds(tmp_path: Path, base: str) -> None:
    """An alert that the base branch or ``dev`` knows leaves no trace in the comment."""
    # GIVEN one alert known on dev, one only on the base's second page, and a new one
    on_dev = _alert("critical", rule="py/on-dev", path="dev.py", number=1)
    on_base = _alert("medium", rule="py/on-base", path="base.py", number=2)
    new = _alert("low", number=3)
    branches = {"dev": [[on_dev]], base: [[], [on_base]]}
    gh = _Gh([_analyses()], [[[on_dev, on_base, new]]], branches)

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh, base_ref=base)

    # THEN
    _title(comment, "CodeQL 1 (Low)", "DAST 0 blocking" if base == "dev" else "DAST not run")
    assert _section(comment, "CodeQL") == (
        "| Severity | Count |\n| --- | --- |\n| Low | 1 |\n\n"
        f"- `frontend/x.ts:15` js/xss (Low)\n\n{CODEQL_LINK}"
    )
    asked = [re.findall(r"ref=([^&]+)", call[-1])[0] for call in gh.codeql_calls()[1:]]
    assert asked == ["refs/pull/7/head", f"refs/heads/{base}", "refs/heads/dev"]


def test_codeql_odd_and_hostile_alerts_stay_inert(tmp_path: Path) -> None:
    """Missing fields still count; a path stays in its code span, a rule id loses Markdown."""
    # GIVEN
    odd = {"number": 2, "rule": None, "most_recent_instance": None}
    alerts = [odd, {"number": 3}, _alert(rule=HOSTILE_TOKEN, path=HOSTILE_PATH, line=1)]

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=_Gh([_analyses()], [[alerts]]))

    # THEN
    assert _title(comment, "CodeQL 3 (1 High, 2 Unknown)") == "Semgrep 0"
    assert comment.count("- `?:?` ? (Unknown)") == 2
    assert "- `abc|d<!-- x -->@octocat.py:1` rule--x--octocatahttp//e (High)" in comment


@pytest.mark.parametrize(
    "analyses",
    [
        [],
        _analyses(2),
        [*_analyses(2), *_analyses(sha="b" * 40)],
        [{}, {"category": ["x"], "commit_sha": HEAD}],
        _analyses(2) * 2,
    ],
)
def test_codeql_not_reported_yet(tmp_path: Path, analyses: list[object]) -> None:
    """Without all three analyses of the head commit there is no count and no alerts call."""
    # GIVEN
    gh, clock = _Gh([analyses]), _Clock()

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh, clock=clock)

    # THEN
    _title(comment, "CodeQL has not reported yet")
    assert _section(comment, "CodeQL") == (
        f"CodeQL had not finished for this commit when the comment was written.\n\n{CODEQL_LINK}"
    )
    assert (len(gh.codeql_calls()), clock.sleeps) == (1, [])


@pytest.mark.parametrize(
    ("analyses", "alerts", "wait", "codeql", "sleeps"),
    [
        ([_analyses(2), _analyses()], [[[_alert()]]], "240", "CodeQL 1 (High)", [15]),
        ([[]], [[[]]], "40", "CodeQL has not reported yet", [15, 15, 10]),
        ([API_FAILURE, _analyses()], [[[]]], "240", "CodeQL 0", [15]),
        ([_analyses()], [API_FAILURE, [[]]], "240", "CodeQL 0", [15]),
        ([[], API_FAILURE], [[[]]], "15", "CodeQL results unavailable", [15]),
        ([API_FAILURE, []], [[[]]], "15", "CodeQL has not reported yet", [15]),
    ],
)
def test_codeql_is_asked_until_final_or_the_deadline(
    tmp_path: Path,
    analyses: list[object],
    alerts: list[object],
    wait: str,
    codeql: str,
    sleeps: list[float],
) -> None:
    """It asks every 15 seconds and a last time at the deadline; the last answer decides."""
    # GIVEN
    gh, clock = _Gh(analyses, alerts), _Clock()

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh, clock=clock, wait_seconds=wait)

    # THEN
    _title(comment, codeql)
    assert clock.sleeps == sleeps


@pytest.mark.parametrize(
    "failure",
    [
        API_FAILURE,
        subprocess.TimeoutExpired(["gh"], 30),
        FileNotFoundError("gh"),
        "not json",
        {"message": "Not Found"},
        [[_alert(), 3]],
        [[{}]],
        [[{**_alert(), "number": True}]],
    ],
)
@pytest.mark.parametrize("failing", ["analyses", "alerts", "prod", "dev"])
def test_codeql_unavailable(tmp_path: Path, failing: str, failure: object) -> None:
    """A failed or odd API answer is no zero, no late analysis and no unfiltered list."""
    # GIVEN one call that goes wrong, with an alert on the head
    gh = _Gh(
        [failure] if failing == "analyses" else [_analyses()],
        [failure] if failing == "alerts" else [[[_alert()]]],
        {failing: failure},
    )

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh, base_ref="prod")

    # THEN
    _title(comment, "CodeQL results unavailable", "DAST not run")
    assert _section(comment, "CodeQL") == (
        "The CodeQL results could not be read from GitHub, so there is no count here.\n\n"
        f"{CODEQL_LINK}"
    )


def test_codeql_analysis_with_an_error_is_not_a_result(tmp_path: Path) -> None:
    """An analysis of the head that ended with an error gives no count and ends the wait."""
    # GIVEN
    analyses = [*_analyses(2), *_analyses(error="out of memory")[2:]]
    gh, clock = _Gh([analyses]), _Clock()

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh, clock=clock, wait_seconds="240")

    # THEN
    _title(comment, "CodeQL results unavailable")
    assert _section(comment, "CodeQL") == (
        "A CodeQL analysis of this commit ended with an error, so there is no result.\n\n"
        f"{CODEQL_LINK}"
    )
    assert (len(gh.codeql_calls()), clock.sleeps) == (1, [])


NEWER = "b" * 40
FAILED_ANALYSES = _analyses(error="out of\nmemory")


@pytest.mark.parametrize(
    ("analyses", "codeql"),
    [
        ([*_analyses(), *FAILED_ANALYSES], "CodeQL 0"),
        ([*FAILED_ANALYSES, *_analyses()], "CodeQL results unavailable"),
        ([*_analyses(sha=NEWER), *_analyses()], "CodeQL has not reported yet"),
        ([*_analyses(sha=NEWER, error="x"), *_analyses()], "CodeQL has not reported yet"),
        ([*_analyses(1, sha=NEWER), *_analyses()], "CodeQL has not reported yet"),
    ],
)
def test_codeql_newest_analysis_of_a_category_decides(
    tmp_path: Path, analyses: list[object], codeql: str
) -> None:
    """Only the newest analysis of a category counts, and only for the head commit."""
    # GIVEN the newest first, as the API lists them
    gh = _Gh([analyses])

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh)

    # THEN
    _title(comment, codeql)


@pytest.mark.parametrize(
    ("analyses", "reason"),
    [
        (API_FAILURE, "gh: Resource not accessible by integration (HTTP 403)"),
        (FAILED_ANALYSES, "analysis error: out of memory"),
    ],
)
def test_codeql_failure_is_named_in_the_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], analyses: object, reason: str
) -> None:
    """The workflow log gets one warning line with what went wrong."""
    # WHEN
    _comment(tmp_path, _semgrep(), gh=_Gh([analyses]), wait_seconds="40")

    # THEN
    assert capsys.readouterr().out == f"::warning::CodeQL: {reason}\n"


def test_run_gh_calls_the_cli_with_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """``gh api`` gets an argument list and a timeout, and inherits the environment."""
    # GIVEN a stand-in for subprocess.run
    seen: dict[str, Any] = {}

    def fake_run(argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        seen.update(options, argv=argv)
        return subprocess.CompletedProcess(argv, 0, stdout="[]")

    monkeypatch.setattr(scan.subprocess, "run", fake_run)

    # WHEN
    output = scan.run_gh(["repos/owner/name"])

    # THEN
    assert output == "[]"
    assert seen["argv"] == ["gh", "api", "repos/owner/name"]
    assert seen["check"] is True and seen["timeout"] > 0 and "env" not in seen
    assert seen["capture_output"] is True and seen["encoding"] == "utf-8"


@pytest.mark.parametrize(
    ("option", "value"),
    [
        ("repo", "owner"),
        ("repo", "owner/name?x=1"),
        ("pr", "0"),
        ("head_sha", "abc123"),
        ("wait_seconds", "-1"),
        ("dast_wait_seconds", "-1"),
        ("base_ref", ""),
        ("base_ref", "-dev"),
        ("base_ref", "/dev"),
        ("base_ref", "dev..prod"),
        ("base_ref", "dev&state=fixed"),
        ("base_ref", "dev\n"),
    ],
)
def test_bad_argument_exits_with_status_2(tmp_path: Path, option: str, value: str) -> None:
    """A bad value stops the script before anything is asked or written."""
    # GIVEN the bad value after the good one, joined so that a leading dash stays a value
    gh = _Gh([[]])
    args = [*_arguments(tmp_path), f"--{option.replace('_', '-')}={value}"]

    # WHEN
    with pytest.raises(SystemExit) as stop:
        scan.main(args, gh=gh)

    # THEN
    assert stop.value.code == 2
    assert gh.calls == []
    assert not (tmp_path / "comment.md").exists()


@pytest.mark.parametrize(
    ("runs", "title", "blocks", "calls"),
    [
        (
            _runs(),
            "DAST has not reported yet",
            ["DAST had not finished for this commit when the comment was written."],
            1,
        ),
        (
            _runs(_run(status="in_progress", conclusion=None)),
            "DAST has not reported yet",
            ["DAST had not finished for this commit when the comment was written.", JOB_LINK],
            1,
        ),
        (
            _runs(_run(name="DAST", conclusion="skipped")),
            "DAST not run",
            ["DAST did not run, because an earlier job of the CI workflow did not pass.", JOB_LINK],
            1,
        ),
        (_runs(_run(conclusion="cancelled")), "DAST produced no result", [UNJUDGED, JOB_LINK], 2),
        (
            API_FAILURE,
            "DAST results unavailable",
            ["The DAST results could not be read from GitHub, so there are no totals here."],
            1,
        ),
    ],
)
def test_dast_without_totals_says_why(
    tmp_path: Path, runs: object, title: str, blocks: list[str], calls: int
) -> None:
    """Every state without totals has its own words in the title and in the section."""
    # GIVEN a job that left no notice
    gh = _Gh([_analyses()], runs=[runs], notes=[[[]]])

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh)

    # THEN
    _title(comment, dast=title)
    assert _section(comment, "DAST") == "\n\n".join(blocks)
    assert len(gh.dast_calls()) == calls


def test_dast_is_not_asked_about_a_pull_request_into_another_branch(tmp_path: Path) -> None:
    """The job runs for pull requests into ``dev`` only, so there is nothing to wait for."""
    # GIVEN
    gh, clock = _Gh([_analyses()]), _Clock()

    # WHEN
    comment = _comment(
        tmp_path, _semgrep(), gh=gh, clock=clock, base_ref="prod", dast_wait_seconds="900"
    )

    # THEN
    _title(comment, dast="DAST not run")
    assert _section(comment, "DAST") == "DAST runs for pull requests into `dev` only."
    assert (gh.dast_calls(), clock.sleeps) == ([], [])


@pytest.mark.parametrize(
    ("message", "conclusion", "title", "after"),
    [
        (FOUND, "failure", "3 blocking", []),
        (
            "schemathesis 0 0 finished; zap-api 0 0 finished; zap-web 1 3 incomplete",
            "failure",
            "1 blocking (1 scan incomplete)",
            ["Not finished, which adds one blocking item each: ZAP web."],
        ),
        (
            "schemathesis 1 0 incomplete; zap-api 1 0 incomplete; zap-web 0 0 finished",
            "failure",
            "2 blocking (2 scans incomplete)",
            ["Not finished, which adds one blocking item each: Schemathesis, ZAP API."],
        ),
        (
            CLEAN,
            "failure",
            "0 blocking (job did not pass)",
            ["Nothing blocks, but the DAST job did not pass. The run shows why."],
        ),
        (
            "schemathesis 0 0 incomplete; zap-api 0 0 finished; zap-web 0 999999 finished",
            "cancelled",
            "0 blocking (1 scan incomplete, job did not pass)",
            [
                "Not finished, which adds one blocking item each: Schemathesis.",
                "Nothing blocks, but the DAST job did not pass. The run shows why.",
            ],
        ),
    ],
)
def test_dast_totals_are_listed_per_scan(
    tmp_path: Path, message: str, conclusion: str, title: str, after: list[str]
) -> None:
    """A table of the three scans, then what did not finish and whether the job passed."""
    # GIVEN
    gh = _Gh([_analyses()], runs=[_runs(_run(conclusion=conclusion))], notes=[[[_note(message)]]])

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh)

    # THEN
    _title(comment, dast=f"DAST {title}")
    rows = [(int(b), int(w)) for b, w in re.findall(r" (\d+) (\d+) ", message)]
    assert _section(comment, "DAST") == "\n\n".join([_table(*rows), *after, JOB_LINK])


def test_dast_takes_the_newest_run_of_the_job_on_any_page(tmp_path: Path) -> None:
    """The highest id wins; runs of other apps and other names are not the job."""
    # GIVEN the newest run of the job between older and unrelated ones, on two pages
    skipped = {"conclusion": "skipped"}
    runs = [
        *_runs(_run(id=3, name="DAST", **skipped), _run(id=9, app={"slug": "other"}, **skipped)),
        *_runs(_run(id=8), _run(id=10, name="Check", **skipped), _run(id=11, app=None, **skipped)),
    ]
    gh = _Gh([_analyses()], runs=[runs], notes=[[[_note("x", "Other")], [_note(FOUND)]]])

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh)

    # THEN
    _title(comment, dast="DAST 3 blocking")
    assert gh.dast_calls()[-1][-1] == "repos/owner/name/check-runs/8/annotations?per_page=100"


HOSTILE_NOTICE = "<!-- x -->@octocat [a](http://e) **b**"


@pytest.mark.parametrize(
    "notes",
    [
        [],
        [_note(CLEAN), _note(CLEAN)],
        [_note(FOUND), _note(HOSTILE_NOTICE)],
        [_note(CLEAN, "DAST totals ")],
        [_note(CLEAN.replace("zap-api", "zap"))],
        [_note("; ".join(reversed(CLEAN.split("; "))))],
        [_note(CLEAN.replace("0 0", "1234567 0", 1))],
        [_note(CLEAN.replace("0 0", "\u0661 0", 1))],
        [_note(CLEAN.replace("finished", "done", 1))],
        [_note(f"{CLEAN}\n")],
        [_note(f"{CLEAN}; {HOSTILE_NOTICE}")],
        [_note(HOSTILE_NOTICE)],
        [_note(None)],
        [_note([CLEAN])],
    ],
)
def test_dast_notice_of_another_form_is_no_result(tmp_path: Path, notes: list[object]) -> None:
    """Only exactly one notice in the gate's own form gives totals, and no other text gets out."""
    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=_Gh([_analyses()], notes=[[notes]]))

    # THEN
    _title(comment, dast="DAST produced no result")
    assert _section(comment, "DAST") == f"{UNJUDGED}\n\n{JOB_LINK}"
    assert "octocat" not in comment


@pytest.mark.parametrize(
    "url",
    [
        None,
        "https://github.com/other/name/actions/runs/5/job/6",
        "https://evil.example/owner/name/actions/runs/5/job/6",
        f"{JOB_URL}?x=1",
        f"{JOB_URL})[a](http://e",
        f"{JOB_URL}\n",
        "https://github.com/owner/name/runs/6",
    ],
)
def test_dast_odd_job_address_gives_no_link(tmp_path: Path, url: object) -> None:
    """The link is built only from the digits of a job of this repository."""
    # GIVEN
    gh = _Gh([_analyses()], runs=[_runs(_run(html_url=url))])

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh)

    # THEN
    assert _section(comment, "DAST") == _table((0, 0), (0, 0), (0, 0))


@pytest.mark.parametrize(
    ("call", "failure"),
    [
        ("runs", subprocess.TimeoutExpired(["gh"], 30)),
        ("runs", FileNotFoundError("gh")),
        ("runs", "not json"),
        ("runs", {"check_runs": []}),
        ("runs", [{}]),
        ("runs", [3]),
        ("runs", _runs(3)),
        ("runs", _runs(_run(id="6"))),
        ("runs", _runs(_run(), _run(id=True))),
        ("notes", API_FAILURE),
        ("notes", {"message": "Not Found"}),
        ("notes", [[3]]),
    ],
)
def test_dast_unavailable(tmp_path: Path, call: str, failure: object) -> None:
    """A failed or odd API answer is no result and no late job."""
    # GIVEN
    gh = _Gh([_analyses()], **{call: [failure]})

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh)

    # THEN
    _title(comment, dast="DAST results unavailable")


def test_dast_failure_is_named_in_the_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The workflow log gets one warning line with what went wrong."""
    # WHEN
    _comment(tmp_path, _semgrep(), gh=_Gh([_analyses()], runs=[API_FAILURE]))

    # THEN
    reason = "gh: Resource not accessible by integration (HTTP 403)"
    assert capsys.readouterr().out == f"::warning::DAST: {reason}\n"


@pytest.mark.parametrize(
    ("runs", "wait", "title", "sleeps"),
    [
        ([_runs(), _runs(_run())], "900", "DAST 0 blocking", [15]),
        ([_runs()], "40", "DAST has not reported yet", [15, 15, 10]),
        ([API_FAILURE, _runs(_run())], "900", "DAST 0 blocking", [15]),
        ([_runs(), API_FAILURE], "15", "DAST results unavailable", [15]),
        ([_runs(_run(conclusion="skipped"))], "900", "DAST not run", []),
        ([_runs(_run(conclusion="failure"))], "900", "DAST produced no result", []),
    ],
)
def test_dast_is_asked_until_final_or_the_deadline(
    tmp_path: Path, runs: list[object], wait: str, title: str, sleeps: list[float]
) -> None:
    """A late job or a failed call is asked again, every other answer ends the wait."""
    # GIVEN a job that left no notice when it says it has no result
    notes = [[[]]] if title == "DAST produced no result" else [[[_note(CLEAN)]]]
    gh, clock = _Gh([_analyses()], runs=runs, notes=notes), _Clock()

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh, clock=clock, dast_wait_seconds=wait)

    # THEN
    _title(comment, dast=title)
    assert clock.sleeps == sleeps


def test_dast_wait_starts_after_the_wait_for_codeql(tmp_path: Path) -> None:
    """A CodeQL wait that used up its time leaves DAST all of its own."""
    # GIVEN neither one ever reports
    gh, clock = _Gh([[]], runs=[_runs()]), _Clock()

    # WHEN
    _comment(tmp_path, _semgrep(), gh=gh, clock=clock, wait_seconds="30", dast_wait_seconds="45")

    # THEN
    assert clock.sleeps == [15] * 5
    asked = ["check-runs" in call[-1] for call in gh.calls]
    assert asked == sorted(asked)


def test_dast_reads_the_notice_the_gate_writes(tmp_path: Path) -> None:
    """The writer and the reader of the notice agree on its title and form."""
    # GIVEN the gate's own line for a run with warnings and one unfinished scan
    gate = _load("dast_gate_writer", ".github/dast/gate.py")
    command = gate.totals_notice(
        [
            gate.ToolResult("schemathesis", 0, errored=25),
            gate.ToolResult("zap-api", 0, errored=12),
            gate.ToolResult("zap-web", 3, "unexpected exit code", errored=3),
        ]
    )
    written = re.fullmatch(r"::notice title=([^:]+)::(.+)", command)
    assert written
    gh = _Gh([_analyses()], notes=[[[_note(written[2], written[1])]]])

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh)

    # THEN
    assert _section(comment, "DAST").startswith(_table((0, 25), (0, 12), (1, 3)))
    _title(comment, dast="DAST 1 blocking (1 scan incomplete)")
