"""Unit tests for the job time check: when it warns, and that CI gives it the right limit."""

import importlib.util
import re
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]


def _load():
    """Import the script by path, since `scripts/` is not a package."""
    spec = importlib.util.spec_from_file_location(
        "check_job_time", ROOT / "scripts" / "ci" / "check_job_time.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_job_time"] = module
    spec.loader.exec_module(module)
    return module


check = _load()


def _run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, seconds: int) -> tuple[int, str]:
    """Check a job with a limit of 20 minutes that started so many seconds ago."""
    monkeypatch.setattr(time, "time", lambda: 1_000_000.0 + seconds)
    summary = tmp_path / "summary.md"
    summary.write_text("before\n", encoding="utf-8")
    arguments = ["--started", "1000000", "--limit-minutes", "20", "--summary", str(summary)]
    return check.main(arguments), summary.read_text(encoding="utf-8")


def test_a_job_up_to_half_of_its_limit_gets_no_warning(monkeypatch, tmp_path, capsys):
    """
    GIVEN a job that has taken exactly half of its limit
    WHEN its time is checked
    THEN the time is printed and added to the summary, without a warning
    """
    status, summary = _run(monkeypatch, tmp_path, 600)

    line = "The job took 10.0 of its 20 minutes (50%)"
    assert (status, capsys.readouterr().out) == (0, f"{line}\n")
    assert summary == f"before\n### Job time\n\n{line}.\n"


def test_a_job_past_half_of_its_limit_gets_a_warning(monkeypatch, tmp_path, capsys):
    """
    GIVEN a job that has taken a little more than half of its limit
    WHEN its time is checked
    THEN GitHub gets a warning, the summary says so, and the job does not fail
    """
    status, summary = _run(monkeypatch, tmp_path, 630)

    line = "The job took 10.5 of its 20 minutes (52%). Find what made it grow"
    assert status == 0
    assert capsys.readouterr().out.startswith(
        f"::warning title=Past half of the time limit::{line}"
    )
    assert summary.startswith(f"before\n### Past half of the time limit\n\n{line}")


def test_the_summary_is_optional(monkeypatch, capsys):
    """
    GIVEN no summary file, as on a developer's machine
    WHEN the time of a job is checked
    THEN the time is printed
    """
    monkeypatch.setattr(time, "time", lambda: 60.0)

    assert check.main(["--started", "0", "--limit-minutes", "2"]) == 0
    assert "1.0 of its 2 minutes" in capsys.readouterr().out


@pytest.mark.parametrize("limit", ["0", "-5", "ten"])
def test_a_limit_that_is_no_number_of_minutes_is_refused(limit):
    """
    GIVEN a limit of zero, below zero or in words
    WHEN the time of a job is checked
    THEN the script ends with the status for bad arguments
    """
    with pytest.raises(SystemExit) as ended:
        check.main(["--started", "0", "--limit-minutes", limit])

    assert ended.value.code == 2


def test_ci_checks_the_job_against_its_own_limit():
    """
    GIVEN the job `python-tests` of ci.yml
    WHEN its limit and the arguments of the check are read
    THEN both name the same number of minutes, and the start is noted in the first step
    """
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job = text.split("\n  python-tests:\n")[1].split("\n  frontend-tests:\n")[0]

    limit = re.findall(r"^    timeout-minutes: (\d+)$", job, re.M)
    checked = re.findall(r"check_job_time\.py .*--limit-minutes (\d+)", job)

    assert limit == checked
    assert len(limit) == 1
    first_step = re.split(r"^      - ", job.split("\n    steps:\n")[1], flags=re.M)[1]
    assert "JOB_STARTED=$(date +%s)" in first_step
