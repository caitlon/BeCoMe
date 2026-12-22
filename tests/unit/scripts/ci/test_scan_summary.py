"""Unit tests for the scan summary comment: every state of a scan reads correctly."""

import importlib.util
import json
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
    line: int = 3,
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
        ({"results": []}, "1", "Semgrep blocks the merge", NO_REPORT),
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


def test_semgrep_findings_are_ordered_by_severity(tmp_path: Path) -> None:
    """The table and the list follow the severity order, ties in report order."""
    # GIVEN
    report = _semgrep(
        [
            _finding("NEW_LEVEL", "d.py", 4, "r.four", "MEDIUM"),
            _finding("WARNING", "c.py", 3, "r.three", None),
            _finding("ERROR", "b.py", 2, "r.two", "HIGH"),
            _finding("WARNING", "a.py", 1, "r.one", "LOW"),
        ]
    )

    # WHEN
    comment = _comment(tmp_path, report)

    # THEN
    assert _section(comment, "Semgrep") == (
        "| Severity | Count |\n| --- | --- |\n"
        "| Error | 1 |\n| Warning | 2 |\n| New_level | 1 |\n\n"
        "- `b.py:2` r.two (ERROR, confidence HIGH)\n"
        "- `c.py:3` r.three (WARNING, confidence unknown)\n"
        "- `a.py:1` r.one (WARNING, confidence LOW)\n"
        "- `d.py:4` r.four (NEW_LEVEL, confidence MEDIUM)\n\n"
        f"{SEMGREP_LINKS}"
    )


def test_semgrep_blocking_with_no_listed_findings(tmp_path: Path) -> None:
    """A blocking scan whose report is empty does not claim that nothing was found."""
    # GIVEN an empty report

    # WHEN
    comment = _comment(tmp_path, _semgrep(), semgrep_exit="1")

    # THEN
    assert _section(comment, "Semgrep") == (
        "The report lists no findings. The workflow run and the platform show why the scan "
        f"blocks.\n\n{SEMGREP_LINKS}"
    )


def test_semgrep_parse_errors_are_grouped_by_file(tmp_path: Path) -> None:
    """Parse errors give one row per file with its distinct ranges; other errors are counted."""
    # GIVEN
    report = _semgrep(
        errors=[
            _parse_error("b.py", [[7, 9]]),
            _parse_error("a.py", [[4, 4], [1, 3]]),
            _parse_error("a.py", [[4, 4]], kind="Syntax error"),
            {"path": "c.py", "type": "Lexical error", "lines": [[1], ["1", "2"], None]},
            _parse_error("e.py", [], kind="Timeout"),
            _parse_error("", []),
            None,
        ]
    )

    # WHEN
    section = _section(_comment(tmp_path, report), "Semgrep")

    # THEN
    assert section == (
        "No new findings.\n\n"
        "| Not fully parsed | Lines |\n| --- | --- |\n"
        "| `a.py` | 1-3, 4 |\n| `b.py` | 7-9 |\n| `c.py` | - |\n\n"
        "Semgrep could not parse these lines, so no rule looked at them. The base commit is "
        "scanned too, so a range can refer to the file before this pull request.\n\n"
        f"Other scan errors: 3.\n\n{SEMGREP_LINKS}"
    )


def test_semgrep_lists_stop_at_ten(tmp_path: Path) -> None:
    """Both lists show ten entries, the most severe findings first, and count the rest."""
    # GIVEN two errors behind ten warnings
    findings = [_finding("WARNING")] * 10 + [_finding("ERROR", "late.py")] * 2
    errors = [_parse_error(f"f{index:02}.py", [[1, 1]]) for index in range(11)]

    # WHEN
    section = _section(_comment(tmp_path, _semgrep(findings, errors)), "Semgrep")

    # THEN
    assert section.count("- `late.py:3`") == 2
    assert section.count("- `api/x.py:3`") == 8
    assert "\n- ... and 2 more\n" in section
    assert section.count("| 1 |") == 10
    assert "\n| ... and 1 more | |\n" in section


def test_semgrep_odd_and_hostile_values_stay_inert(tmp_path: Path) -> None:
    """Odd fields still count; paths stay in their code span, the rest loses all Markdown."""
    # GIVEN missing and wrongly typed fields, a lone surrogate and Markdown in every value
    odd = {"path": 5, "start": [], "check_id": None, "extra": {"severity": None}}
    hostile = _finding(HOSTILE_TOKEN, HOSTILE_PATH, 1, HOSTILE_TOKEN, HOSTILE_TOKEN)
    findings = [None, {}, odd, _finding(path="a\ud800.py"), hostile]

    # WHEN
    comment = _comment(tmp_path, _semgrep(findings, [_parse_error(HOSTILE_PATH, [[1, 1]])]))

    # THEN
    token = "rule--x--octocatahttp//e"
    assert comment.count("- `?:?` ? (unknown, confidence unknown)") == 3
    assert "- `a?.py:3`" in comment
    assert f"- `abc|d<!-- x -->@octocat.py:1` {token} ({token}, confidence {token})" in comment
    assert "| `abc\\|d<!-- x -->@octocat.py` | 1 |" in comment
    assert f"| {token.capitalize()} | 1 |" in comment


def test_missing_argument_exits_with_status_2() -> None:
    """Every option is required."""
    # GIVEN no arguments

    # WHEN
    with pytest.raises(SystemExit) as stop:
        scan.main([])

    # THEN
    assert stop.value.code == 2


def test_unwritable_output_exits_with_status_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A comment that cannot be written fails the step and says why."""
    # WHEN the output lies in a directory that does not exist
    status = scan.main(_arguments(tmp_path, output=str(tmp_path / "missing" / "comment.md")))

    # THEN
    assert status == 1
    assert "cannot write" in capsys.readouterr().err
