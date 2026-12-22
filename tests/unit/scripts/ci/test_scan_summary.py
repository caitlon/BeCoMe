"""Unit tests for the scan summary comment: every state of Semgrep and CodeQL reads correctly."""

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


def _load() -> ModuleType:
    """Import the script by path, since `scripts/` is not a package."""
    spec = importlib.util.spec_from_file_location(
        "scan_summary", ROOT / "scripts" / "ci" / "scan_summary.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["scan_summary"] = module
    spec.loader.exec_module(module)
    return module


scan = _load()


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
    holds the answer for each branch that has alerts of its own.
    """

    def __init__(
        self,
        analyses: Sequence[object],
        alerts: Sequence[object] = ([[]],),
        branches: dict[str, object] | None = None,
    ) -> None:
        self._queues = {"analyses": list(analyses), "alerts": list(alerts)}
        self._branches = branches or {}
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        if branch := re.search(r"ref=refs/heads/([^&]+)", args[-1]):
            answer = self._branches.get(branch[1], [[]])
        else:
            queue = self._queues["analyses" if "/analyses?" in args[-1] else "alerts"]
            answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer)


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


def _title(comment: str, codeql: str = "CodeQL 0") -> str:
    """Return Semgrep's part of the title, after checking the prefix and CodeQL's part."""
    line = comment.splitlines()[1]
    assert line.startswith("### Security scan: ") and line.endswith(f", {codeql}")
    return line.removeprefix("### Security scan: ").removesuffix(f", {codeql}")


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
        "<!-- semgrep-summary -->\n### Security scan: Semgrep 0, CodeQL 0\n\n"
        f"#### Semgrep\n\nNo new findings.\n\n{SEMGREP_LINKS}\n\n"
        f"#### CodeQL\n\nNo new alerts.\n\n{CODEQL_LINK}\n"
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
    assert build["permissions"] == {"contents": "read", "security-events": "read"}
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
    assert int(wait) + 120 < build["timeout-minutes"] * 60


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
    assert gh.calls == [
        [f"{api}/analyses?ref=refs/pull/7/head&{query}"],
        ["--paginate", "--slurp", f"{api}/alerts?ref=refs/pull/7/head&{query}&state=open"],
        ["--paginate", "--slurp", f"{api}/alerts?ref=refs/heads/dev&{query}&state=open"],
    ]


@pytest.mark.parametrize("base", ["prod", "release/1.0_a-b"])
def test_codeql_counts_only_the_alerts_the_pull_request_adds(tmp_path: Path, base: str) -> None:
    """An alert already open on the base branch or on ``dev`` leaves no trace in the comment."""
    # GIVEN one alert open on dev, one only on the base's second page, and a new one
    on_dev = _alert("critical", rule="py/on-dev", path="dev.py", number=1)
    on_base = _alert("medium", rule="py/on-base", path="base.py", number=2)
    new = _alert("low", number=3)
    branches = {"dev": [[on_dev]], base: [[], [on_base]]}
    gh = _Gh([_analyses()], [[[on_dev, on_base, new]]], branches)

    # WHEN
    comment = _comment(tmp_path, _semgrep(), gh=gh, base_ref=base)

    # THEN
    _title(comment, "CodeQL 1 (Low)")
    assert _section(comment, "CodeQL") == (
        "| Severity | Count |\n| --- | --- |\n| Low | 1 |\n\n"
        f"- `frontend/x.ts:15` js/xss (Low)\n\n{CODEQL_LINK}"
    )
    asked = [re.findall(r"ref=([^&]+)", call[-1])[0] for call in gh.calls[1:]]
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
    assert (len(gh.calls), clock.sleeps) == (1, [])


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
    _title(comment, "CodeQL results unavailable")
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
    assert (len(gh.calls), clock.sleeps) == (1, [])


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
