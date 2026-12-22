"""Unit tests for the scan summary comment: every state of a scan reads correctly."""

import importlib.util
import json
import re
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


def _arguments(tmp_path: Path, **changes: str) -> list[str]:
    """Build the command line, with any option replaced by name (``semgrep_exit="1"``)."""
    values = {
        "semgrep_report": str(tmp_path / "semgrep-summary.json"),
        "semgrep_exit": "0",
        "run_url": RUN_URL,
        "output": str(tmp_path / "comment.md"),
    }
    values.update(changes)
    return [part for key, value in values.items() for part in (f"--{key.replace('_', '-')}", value)]


def _comment(tmp_path: Path, report: object = None, **changes: str) -> str:
    """Run ``main`` on a report (an object, the raw text, or None for no file)."""
    if report is not None:
        text = report if isinstance(report, str) else json.dumps(report)
        (tmp_path / "semgrep-summary.json").write_text(text, encoding="utf-8")
    assert scan.main(_arguments(tmp_path, **changes)) == 0
    return (tmp_path / "comment.md").read_text(encoding="utf-8")


def _title(comment: str) -> str:
    """Return the title line without its fixed prefix."""
    line = comment.splitlines()[1]
    assert line.startswith("### Security scan: ")
    return line.removeprefix("### Security scan: ")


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
        "<!-- semgrep-summary -->\n### Security scan: Semgrep 0\n\n"
        f"#### Semgrep\n\nNo new findings.\n\n{SEMGREP_LINKS}\n"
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


@pytest.mark.parametrize("option", ["semgrep-report", "semgrep-exit", "run-url", "output"])
def test_missing_argument_exits_with_status_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], option: str
) -> None:
    """Every option is required."""
    # GIVEN the command line without one option and its value
    args = _arguments(tmp_path)
    at = args.index(f"--{option}")

    # WHEN
    with pytest.raises(SystemExit) as stop:
        scan.main(args[:at] + args[at + 2 :])

    # THEN
    assert stop.value.code == 2
    assert f"required: --{option}" in capsys.readouterr().err


def test_workflow_posts_what_the_script_builds_with_the_least_rights() -> None:
    """The posting job looks for the script's marker, only it may write, and the report the
    script reads is the downloaded one."""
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
    assert build["permissions"] == {"contents": "read"}
    assert post["permissions"] == {"pull-requests": "write"}
    assert not any("actions/checkout" in step.get("uses", "") for step in post["steps"])
    assert settings["permissions"] == {"contents": "read"}
    assert [job for job in jobs if "permissions" in job] == [build, post]
    assert fetch["with"]["path"].startswith("${{ runner.temp }}/")
    assert script["env"]["REPORT"] == f"{fetch['with']['path']}/semgrep-summary.json"
    assert '--semgrep-report "$REPORT"' in script["run"]


def test_unwritable_output_exits_with_status_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A comment that cannot be written fails the step and says why."""
    # WHEN the output lies in a directory that does not exist
    status = scan.main(_arguments(tmp_path, output=str(tmp_path / "missing" / "comment.md")))

    # THEN
    assert status == 1
    assert "cannot write" in capsys.readouterr().err
