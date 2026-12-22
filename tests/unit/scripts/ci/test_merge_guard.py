"""Unit tests for the step of `.github/workflows/merge-guard.yml` that can block a merge.

The step is taken out of the workflow as it stands and run the way GitHub runs it, with a stand-in
for `gh` first on PATH that prints a prepared pull request. No test sends a request.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[4]
WORKFLOW = ROOT / ".github" / "workflows" / "merge-guard.yml"
GOOD_TITLE = "fix: keep the chat history after Stop"
UNREADABLE = "::error title=Merge guard::Could not read the pull request."

GH_STUB = """#!/bin/sh
echo "$*" >> "$STUB_GH_LOG"
cat "$STUB_GH_ANSWER"
exit "$STUB_GH_EXIT"
"""


def _workflow() -> dict[Any, Any]:
    """Return the parsed workflow."""
    yaml = pytest.importorskip("yaml", reason="the docs extra supplies PyYAML")
    parsed: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return parsed


def _step() -> dict[str, Any]:
    """Return the only step of the only job."""
    jobs = _workflow()["jobs"]
    assert list(jobs) == ["merge-guard"]
    (step,) = jobs["merge-guard"]["steps"]
    return dict(step)


def _pull_request(
    title: str = GOOD_TITLE,
    *,
    base: str = "dev",
    author: str = "someone",
    labels: tuple[str, ...] = (),
) -> str:
    """Return the fields of the API's answer that the step reads."""
    return json.dumps(
        {
            "title": title,
            "base": {"ref": base},
            "user": {"login": author},
            "labels": [{"name": name} for name in labels],
        }
    )


def _run(tmp_path: Path, answer: str, gh_exit: int = 0) -> subprocess.CompletedProcess[str]:
    """Run the step's script with `gh` answering `answer`, and check that it asked once."""
    if shutil.which("jq") is None:
        pytest.skip("the step needs `jq`")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "gh"
    stub.write_text(GH_STUB, encoding="utf-8")
    stub.chmod(0o755)
    (tmp_path / "answer.json").write_text(answer, encoding="utf-8")
    script = tmp_path / "step.sh"
    script.write_text(_step()["run"], encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    env = dict(os.environ)
    env.update(
        PATH=str(bin_dir) + os.pathsep + os.environ["PATH"],
        STUB_GH_LOG=str(tmp_path / "gh.log"),
        STUB_GH_ANSWER=str(tmp_path / "answer.json"),
        STUB_GH_EXIT=str(gh_exit),
        GH_TOKEN="unused",
        REPO="owner/repo",
        PR_NUMBER="7",
    )
    assert shutil.which("gh", path=env["PATH"]) == str(stub), "gh is not the stand-in"
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(  # noqa: S603 - fixed argv; the script is the workflow's own step
        [bash, "-e", str(script)],
        env=env,
        cwd=work,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    calls = (tmp_path / "gh.log").read_text(encoding="utf-8").splitlines()
    assert calls == ["api repos/owner/repo/pulls/7"], "one request serves both rules"
    assert list(work.iterdir()) == [], "a title ran as a command"
    return result


def _errors(result: subprocess.CompletedProcess[str]) -> list[str]:
    """Return the printed lines of a failed run, each of which must be the guard's own error."""
    lines = result.stdout.splitlines()
    assert result.returncode == 1, result.stdout + result.stderr
    assert lines
    assert all(line.startswith("::error title=Merge guard::") for line in lines), lines
    return lines


@pytest.mark.parametrize(
    "title",
    [
        *(
            f"{name}: change one thing"
            for name in ("feat", "fix", "refactor", "test", "docs", "chore", "ci", "style")
        ),
        "fix: quote the user's \"name\" and 'role'",
        "fix: run $(touch pwned) and `touch pwned` as text",
        "fix: ::error::not a command",
        "fix: 100%s of %d",
        "docs: popis metody pro šest expertů",
        "fix: " + "x" * 67,
        "fix: " + "ř" * 67,
        "fix: " + "\N{PARTY POPPER}" * 67,
    ],
)
def test_good_title_passes(tmp_path: Path, title: str) -> None:
    """GIVEN a title of the right form and length, WHEN checking, THEN the step passes."""
    result = _run(tmp_path, _pull_request(title))

    assert result.returncode == 0, result.stdout + result.stderr
    assert "::error" not in result.stdout


@pytest.mark.parametrize(
    "title",
    [
        "Keep the chat history",
        "fix keep the chat history",
        "fix:keep the chat history",
        "fix:  keep the chat history",
        "fix : keep the chat history",
        "fix: ",
        "Fix: keep the chat history",
        "fix(api): keep the chat history",
        "fix!: keep the chat history",
        "feature: keep the chat history",
        "tests: keep the chat history",
        "a fix: keep the chat history",
        "note\nfix: keep the chat history",
        "fix: keep the chat\nhistory",
        "fix: keep the chat\rhistory",
        "fix: keep the chat history\n",
        'Revert "fix: keep the chat history"',
        "chore(deps): bump semver from 6.3.1 to 6.3.2",
        "",
    ],
)
def test_wrong_form_blocks(tmp_path: Path, title: str) -> None:
    """GIVEN a title of another form, WHEN checking, THEN one error shows the form and the fix."""
    (error,) = _errors(_run(tmp_path, _pull_request(title)))

    assert 'does not have the form "<type>: <short description>"' in error
    assert "one of feat, fix, refactor, test, docs, chore, ci, style, in small letters" in error
    assert "Example: fix: " in error
    assert "Edit the title on the pull request page" in error


@pytest.mark.parametrize("letter", ["x", "ř", "\N{PARTY POPPER}"])
def test_title_of_73_characters_blocks(tmp_path: Path, letter: str) -> None:
    """GIVEN one character over the limit, WHEN checking, THEN the error counts characters."""
    title = "fix: " + letter * 68

    (error,) = _errors(_run(tmp_path, _pull_request(title)))

    assert f"The title has 73 characters, and the limit is 72: {title}" in error


@pytest.mark.parametrize(
    ("title", "shown"),
    [
        ("::error::stop", "::error::stop"),
        ("##[stop-commands]x", "##[stop-commands]x"),
        ("a\n::warning::b\r\n::notice::c", "a%0A::warning::b%0D%0A::notice::c"),
        ("a%0A::warning::b", "a%250A::warning::b"),
        ("$(touch pwned) `touch pwned` \"'%s", "$(touch pwned) `touch pwned` \"'%25s"),
    ],
)
def test_title_is_printed_as_text(tmp_path: Path, title: str, shown: str) -> None:
    """GIVEN a title that looks like a command, WHEN it is refused, THEN it stays in the message."""
    (error,) = _errors(_run(tmp_path, _pull_request(title)))

    assert f": {shown}%0A" in error


def test_long_title_is_printed_as_text_in_both_errors(tmp_path: Path) -> None:
    """GIVEN a long title with a line break, WHEN it is refused, THEN no error line is split."""
    tail = "x" * 70

    form, length = _errors(_run(tmp_path, _pull_request(f"fix: a%\n::warning::b {tail}")))

    shown = f": fix: a%25%0A::warning::b {tail}%0A"
    assert shown in form
    assert shown in length


def test_one_run_reports_every_problem(tmp_path: Path) -> None:
    """GIVEN the label and a title wrong in both ways, WHEN checking, THEN three errors come."""
    label, form, length = _errors(
        _run(tmp_path, _pull_request("x" * 80, labels=("size:S", "do-not-merge")))
    )

    assert "carries the do-not-merge label" in label
    assert "does not have the form" in form
    assert "The title has 80 characters" in length


@pytest.mark.parametrize(
    ("base", "author"),
    [("dev", "dependabot[bot]"), ("prod", "someone")],
    ids=["dependabot", "promotion"],
)
def test_exemption_covers_the_title_only(tmp_path: Path, base: str, author: str) -> None:
    """GIVEN an exempt pull request, WHEN checking, THEN its title passes and the label blocks."""
    title = "Any title " + "x" * 80
    for folder in ("plain", "labelled"):
        (tmp_path / folder).mkdir()

    plain = _run(tmp_path / "plain", _pull_request(title, base=base, author=author))
    labelled = _run(
        tmp_path / "labelled",
        _pull_request(title, base=base, author=author, labels=("do-not-merge",)),
    )

    assert plain.returncode == 0, plain.stdout + plain.stderr
    (error,) = _errors(labelled)
    assert "carries the do-not-merge label" in error


@pytest.mark.parametrize(
    ("answer", "gh_exit"),
    [
        (_pull_request(), 1),
        ("", 0),
        ("not json", 0),
        ('{"message": "Not Found"}', 0),
        (json.dumps({**json.loads(_pull_request()), "title": None}), 0),
        (json.dumps({**json.loads(_pull_request()), "base": {}}), 0),
        (json.dumps({**json.loads(_pull_request()), "labels": None}), 0),
    ],
    ids=["gh-fails", "empty", "not-json", "not-found", "no-title", "no-base", "no-labels"],
)
def test_unreadable_answer_blocks(tmp_path: Path, answer: str, gh_exit: int) -> None:
    """GIVEN no usable answer from the API, WHEN checking, THEN the step fails and says so."""
    assert _errors(_run(tmp_path, answer, gh_exit)) == [UNREADABLE]


def test_script_takes_nothing_from_the_event_but_env() -> None:
    """GIVEN the step, WHEN reading it, THEN no expression sits in the script and no title in env."""
    step = _step()

    assert "${{" not in step["run"]
    assert step["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "PR_NUMBER": "${{ github.event.pull_request.number }}",
        "REPO": "${{ github.repository }}",
    }


def test_every_change_of_title_or_label_starts_the_check() -> None:
    """GIVEN the workflow, WHEN reading its trigger, THEN title and label changes are in it."""
    # YAML 1.1 reads the key `on` as true.
    trigger = _workflow()[True]["pull_request"]

    assert set(trigger["branches"]) == {"dev", "prod"}
    assert {"opened", "reopened", "synchronize", "labeled", "unlabeled", "edited"} == set(
        trigger["types"]
    )


def test_contributing_states_the_rule_of_the_check() -> None:
    """GIVEN CONTRIBUTING.md, WHEN comparing with the step, THEN types and limit are the same."""
    script = _step()["run"]
    types = re.search(r"def types: (\[[^\]]+\]);", script)
    limit = re.search(r"def limit: (\d+);", script)
    assert types and limit
    text = " ".join((ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8").split())
    section = re.search(r"with a type from this list: ([^.]+)\.", text)
    assert section, "CONTRIBUTING.md no longer lists the types"

    assert re.findall(r"`([a-z]+)`", section.group(1)) == json.loads(types.group(1))
    assert f"at most {limit.group(1)} characters" in text
