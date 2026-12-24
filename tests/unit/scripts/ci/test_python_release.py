"""Unit tests for the script that reads the Python release of the API image, and for the action
that installs that release in CI."""

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "ci" / "python-release.sh"
ACTION = ROOT / ".github" / "actions" / "setup-python-uv" / "action.yml"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    """Run scripts/ci/python-release.sh."""
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        [str(SCRIPT), *args], capture_output=True, text=True, timeout=60, check=False
    )


def test_the_api_image_names_an_exact_release() -> None:
    """GIVEN the Dockerfile of the API image, WHEN reading its release, THEN it is an exact one."""
    result = _run()

    assert result.returncode == 0, result.stderr
    assert re.fullmatch(r"\d+\.\d+\.\d+\n", result.stdout)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (
            "FROM python:3.13-alpine AS builder\nFROM python:3.13-alpine AS runtime\n",
            "python:3.13-alpine in {} is not python:X.Y.Z-alpine",
        ),
        (
            "FROM python:3.13.1-alpine AS builder\nFROM python:3.13.2-alpine AS runtime\n",
            "the stages of {} name different Python releases",
        ),
        ("FROM nginx:1.0-alpine\n", "no python base image in {}"),
    ],
    ids=["rolling-tag", "two-releases", "no-python-base"],
)
def test_a_dockerfile_without_one_exact_release_is_refused(
    tmp_path: Path, content: str, message: str
) -> None:
    """GIVEN a Dockerfile that names no single exact release, WHEN reading it, THEN the script
    fails, says why and prints no release."""
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(content, encoding="utf-8")

    result = _run(str(dockerfile))

    assert result.returncode == 1
    assert result.stderr.startswith("ERROR: ")
    assert message.format(dockerfile) in result.stderr
    assert result.stdout == ""


def test_the_action_installs_the_release_the_script_reads(tmp_path: Path) -> None:
    """GIVEN the action that sets up Python, WHEN its step that runs the script has run, THEN
    setup-uv gets that step's output, which is the script's release."""
    yaml = pytest.importorskip("yaml", reason="the docs extra supplies PyYAML")
    steps = yaml.safe_load(ACTION.read_text(encoding="utf-8"))["runs"]["steps"]
    [reader] = [step for step in steps if "python-release.sh" in step.get("run", "")]
    [setup] = [step for step in steps if step.get("uses", "").startswith("astral-sh/setup-uv@")]
    output = tmp_path / "output"

    result = subprocess.run(  # noqa: S603 - the step's own script, which reads one file
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", reader["run"]],  # noqa: S607
        env={**os.environ, "GITHUB_WORKSPACE": str(ROOT), "GITHUB_OUTPUT": str(output)},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert output.read_text(encoding="utf-8") == f"release={_run().stdout}"
    assert setup["with"]["python-version"] == f"${{{{ steps.{reader['id']}.outputs.release }}}}"
    assert steps.index(reader) < steps.index(setup)
