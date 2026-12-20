"""Unit tests for the coverage path check: a collision, a gap or the old naming fails it."""

import importlib.util
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]

TRACKED = {
    "api/__init__.py",
    "api/exceptions.py",
    "api/routes/projects.py",
    "src/__init__.py",
    "src/exceptions.py",
}


def _load():
    """Import the script by path, since `scripts/` is not a package."""
    spec = importlib.util.spec_from_file_location(
        "check_coverage_paths", ROOT / "scripts" / "ci" / "check_coverage_paths.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_coverage_paths"] = module
    spec.loader.exec_module(module)
    return module


check = _load()
REAL_TRACKED_FILES = check.tracked_files


@pytest.fixture(autouse=True)
def _tracked_files(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the git call, so no test needs a repository.

    The tests that list the real tracked files use the saved original.
    """
    monkeypatch.setattr(check, "tracked_files", lambda: set(TRACKED))


def _write(tmp_path: Path, filenames: Iterable[str]) -> Path:
    """Write a coverage XML report with one ``<class>`` row per filename."""
    classes = "".join(
        f'<class name="{Path(name).name}" filename="{name}" line-rate="1"/>' for name in filenames
    )
    path = tmp_path / "coverage.xml"
    path.write_text(
        '<?xml version="1.0" ?><coverage><packages><package name=".">'
        f"<classes>{classes}</classes></package></packages></coverage>",
        encoding="utf-8",
    )
    return path


def _run(path: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    """Run ``main`` on a report and return the status with captured stdout and stderr."""
    status = check.main([str(path)])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def test_report_naming_every_tracked_file_once_succeeds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """GIVEN a report whose filenames equal the tracked files WHEN checked THEN it exits 0."""
    status, out, err = _run(_write(tmp_path, sorted(TRACKED)), capsys)

    assert status == 0
    assert out.strip() == "Coverage report: 5 files, each tracked file named once"
    assert err == ""


def test_duplicated_filename_fails_and_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """GIVEN one filename on two rows WHEN checked THEN it fails and names that filename."""
    path = _write(tmp_path, [*sorted(TRACKED), "src/exceptions.py"])

    status, out, err = _run(path, capsys)

    assert status == 1
    assert out == ""
    assert "1 filename(s) on more than one row" in err
    assert "  src/exceptions.py" in err
    assert "missing" not in err


def test_missing_file_fails_and_is_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """GIVEN a tracked file absent from the report WHEN checked THEN it fails and names it."""
    path = _write(tmp_path, sorted(TRACKED - {"api/routes/projects.py"}))

    status, _, err = _run(path, capsys)

    assert status == 1
    assert "1 tracked file(s) missing from the report" in err
    assert "  api/routes/projects.py" in err


def test_extra_file_fails_and_is_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """GIVEN a report row for a file git does not track WHEN checked THEN it fails and names it."""
    path = _write(tmp_path, [*sorted(TRACKED), "api/zz_probe.py"])

    status, _, err = _run(path, capsys)

    assert status == 1
    assert "1 report filename(s) that are not tracked files" in err
    assert "  api/zz_probe.py" in err


def test_report_in_the_old_shape_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """GIVEN filenames without the api/ or src/ prefix WHEN checked THEN it fails on both sides."""
    path = _write(tmp_path, ["__init__.py", "exceptions.py", "routes/projects.py"])

    status, _, err = _run(path, capsys)

    assert status == 1
    assert "5 tracked file(s) missing from the report" in err
    assert "3 report filename(s) that are not tracked files" in err
    assert "  exceptions.py" in err
    assert "  routes/projects.py" in err


def test_missing_report_file_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """GIVEN no report file WHEN checked THEN it fails as an unusable report."""
    status, out, err = _run(tmp_path / "absent.xml", capsys)

    assert status == 1
    assert out == ""
    assert "no usable coverage report" in err


def test_report_that_is_not_xml_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """GIVEN a file that is not XML WHEN checked THEN it fails as an unusable report."""
    path = tmp_path / "coverage.xml"
    path.write_text("coverage: 99% {", encoding="utf-8")

    status, _, err = _run(path, capsys)

    assert status == 1
    assert "no usable coverage report" in err


def test_report_without_class_elements_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """GIVEN XML with no <class> element WHEN checked THEN it fails as an unusable report."""
    path = tmp_path / "coverage.xml"
    path.write_text("<coverage><packages/></coverage>", encoding="utf-8")

    status, _, err = _run(path, capsys)

    assert status == 1
    assert "no usable coverage report" in err
    assert "no <class> element" in err


def test_class_without_filename_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """GIVEN a <class> element with no filename attribute WHEN checked THEN it fails."""
    path = tmp_path / "coverage.xml"
    path.write_text('<coverage><class name="x"/></coverage>', encoding="utf-8")

    status, _, err = _run(path, capsys)

    assert status == 1
    assert "a <class> element has no filename" in err


def test_class_with_empty_filename_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """GIVEN a <class> element whose filename is empty WHEN checked THEN it fails."""
    path = tmp_path / "coverage.xml"
    path.write_text('<coverage><class name="x" filename=""/></coverage>', encoding="utf-8")

    status, _, err = _run(path, capsys)

    assert status == 1
    assert "a <class> element has no filename" in err


def test_report_with_a_dtd_and_an_entity_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """GIVEN a report with a DOCTYPE and an internal entity WHEN checked THEN it is refused unread."""
    path = tmp_path / "coverage.xml"
    path.write_text(
        '<?xml version="1.0" ?><!DOCTYPE coverage [<!ENTITY x "api/exceptions.py">]>'
        '<coverage><class name="x" filename="&x;"/></coverage>',
        encoding="utf-8",
    )

    status, out, err = _run(path, capsys)

    assert status == 1
    assert out == ""
    assert "no usable coverage report" in err
    assert "declares a DTD or an entity" in err
    assert "tracked file(s) missing" not in err


def test_report_with_a_dtd_and_no_entity_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """GIVEN a report with a DOCTYPE and no entity WHEN checked THEN it is refused unread."""
    path = tmp_path / "coverage.xml"
    path.write_text(
        '<?xml version="1.0" ?>'
        '<!DOCTYPE coverage SYSTEM "http://cobertura.sourceforge.net/xml/coverage-04.dtd">'
        '<coverage><class name="x" filename="api/exceptions.py"/></coverage>',
        encoding="utf-8",
    )

    status, out, err = _run(path, capsys)

    assert status == 1
    assert out == ""
    assert "no usable coverage report" in err
    assert "declares a DTD or an entity" in err
    assert "tracked file(s) missing" not in err


def test_tracked_files_splits_the_nul_separated_listing(monkeypatch: pytest.MonkeyPatch) -> None:
    """GIVEN git printing NUL-separated paths WHEN listed THEN each path is kept verbatim."""
    calls: list[list[str]] = []

    def _fake_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="api/a.py\0src/b.py\0", stderr="")

    monkeypatch.setattr(check.subprocess, "run", _fake_run)

    assert REAL_TRACKED_FILES() == {"api/a.py", "src/b.py"}
    assert "-z" in calls[0]


def test_git_failure_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """GIVEN git failing to list the files WHEN checked THEN it fails and says so."""

    def _broken() -> set[str]:
        raise subprocess.CalledProcessError(128, ["git"])

    monkeypatch.setattr(check, "tracked_files", _broken)

    status, _, err = _run(_write(tmp_path, sorted(TRACKED)), capsys)

    assert status == 1
    assert "could not list the tracked Python files with git" in err


def test_long_lists_are_capped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """GIVEN 12 missing and 12 extra files WHEN checked THEN each list shows 10 names and a count."""
    tracked = {f"src/m{index:02d}.py" for index in range(12)}
    monkeypatch.setattr(check, "tracked_files", lambda: tracked)
    path = _write(tmp_path, [f"api/x{index:02d}.py" for index in range(12)])

    status, _, err = _run(path, capsys)

    assert status == 1
    assert err.count("  src/m") == check.MAX_LISTED
    assert err.count("  api/x") == check.MAX_LISTED
    assert err.count("  ... and 2 more") == 2


def test_list_at_the_cap_has_no_overflow_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """GIVEN exactly the capped number of missing files WHEN checked THEN all are listed."""
    tracked = {f"src/m{index:02d}.py" for index in range(check.MAX_LISTED)}
    monkeypatch.setattr(check, "tracked_files", lambda: tracked)
    path = _write(tmp_path, ["src/other.py"])

    _, _, err = _run(path, capsys)

    assert err.count("  src/m") == check.MAX_LISTED
    assert "... and" not in err


def test_compare_returns_no_problems_for_equal_sets() -> None:
    """GIVEN filenames equal to the expected set WHEN compared THEN there is no problem."""
    assert check.compare(sorted(TRACKED), set(TRACKED)) == []


def test_missing_argument_exits_with_status_two(capsys: pytest.CaptureFixture[str]) -> None:
    """GIVEN no report argument WHEN parsed THEN argparse exits 2."""
    with pytest.raises(SystemExit) as raised:
        check.main([])

    assert raised.value.code == 2
    assert "report" in capsys.readouterr().err


def test_real_git_listing_covers_both_packages(monkeypatch: pytest.MonkeyPatch) -> None:
    """GIVEN this repository WHEN git lists the tracked files THEN both colliding names appear."""
    monkeypatch.chdir(ROOT)

    files = REAL_TRACKED_FILES()

    assert files
    assert all(name.startswith(("api/", "src/")) and name.endswith(".py") for name in files)
    assert {"api/exceptions.py", "src/exceptions.py"} <= files
