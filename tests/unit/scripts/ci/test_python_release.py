"""Unit tests for the script that reads the Python release of the API image, and for the action
that installs that release in CI."""

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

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
        (
            "FROM python:3.13.1-alpine AS builder\n"
            "from --platform=linux/amd64 docker.io/library/python:3.12-alpine AS runtime\n",
            "docker.io/library/python:3.12-alpine in {} is not python:X.Y.Z-alpine",
        ),
        (
            "FROM python:3.13.1-alpine AS builder\nFROM ${REGISTRY}python:3.12-alpine AS runtime\n",
            "${{REGISTRY}}python:3.12-alpine in {} is not python:X.Y.Z-alpine",
        ),
        (
            "FROM python:3.13.1-alpine AS builder\nFROM 'python:3.12-alpine' AS runtime\n",
            "'python:3.12-alpine' in {} is not python:X.Y.Z-alpine",
        ),
        (
            "FROM python:3.13.1-alpine AS builder\nFROM \\\n  python:3.12-alpine AS runtime\n",
            "\\ in {} is not python:X.Y.Z-alpine",
        ),
        ("FROM nginx:1.0-alpine\n", "no python base image in {}"),
    ],
    ids=[
        "rolling-tag",
        "two-releases",
        "other-spelling",
        "variable",
        "quotes",
        "continued-line",
        "no-python-base",
    ],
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


def _action_steps() -> list[dict[str, Any]]:
    """Return the steps of the action that sets up Python."""
    yaml = pytest.importorskip("yaml", reason="the docs extra supplies PyYAML")
    steps: list[dict[str, Any]] = yaml.safe_load(ACTION.read_text(encoding="utf-8"))["runs"][
        "steps"
    ]
    return steps


def _run_reader(workspace: Path, output: Path) -> subprocess.CompletedProcess[str]:
    """Run the action's step that reads the release, with the shell options of a runner."""
    [reader] = [step for step in _action_steps() if "python-release.sh" in step.get("run", "")]
    return subprocess.run(  # noqa: S603 - the step's own script, which reads one file
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", reader["run"]],  # noqa: S607
        env={**os.environ, "GITHUB_WORKSPACE": str(workspace), "GITHUB_OUTPUT": str(output)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_the_action_installs_the_release_the_script_reads(tmp_path: Path) -> None:
    """GIVEN the action that sets up Python, WHEN its step that runs the script has run, THEN
    setup-uv gets that step's output, which is the script's release."""
    steps = _action_steps()
    [reader] = [step for step in steps if "python-release.sh" in step.get("run", "")]
    [setup] = [step for step in steps if step.get("uses", "").startswith("astral-sh/setup-uv@")]
    output = tmp_path / "output"

    result = _run_reader(ROOT, output)

    assert result.returncode == 0, result.stderr
    assert output.read_text(encoding="utf-8") == f"release={_run().stdout}"
    assert setup["with"]["python-version"] == f"${{{{ steps.{reader['id']}.outputs.release }}}}"
    assert steps.index(reader) < steps.index(setup)


def test_the_action_stops_when_the_release_is_not_exact(tmp_path: Path) -> None:
    """GIVEN a checkout whose Dockerfile names a rolling tag, WHEN the action reads the release,
    THEN the step fails and passes no empty version on."""
    script = tmp_path / "scripts" / "ci" / SCRIPT.name
    script.parent.mkdir(parents=True)
    shutil.copy(SCRIPT, script)
    (tmp_path / "docker").mkdir()
    (tmp_path / "docker" / "Dockerfile").write_text("FROM python:3.13-alpine\n", encoding="utf-8")
    output = tmp_path / "output"

    result = _run_reader(tmp_path, output)

    assert result.returncode == 1
    assert "is not python:X.Y.Z-alpine" in result.stderr
    assert not output.exists()
