"""Unit test for `scripts/ci/e2e-local.sh`: its database container goes with its volume.

The real script runs with a stub `docker` first on PATH that finds a container of an earlier run
and refuses to start a new one. So the script stops before the API and the tests, and both places
that remove the container have run.
"""

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "ci" / "e2e-local.sh"

DOCKER_STUB = """#!/bin/sh
echo "$*" >> "$STUB_DOCKER_LOG"
case "$1" in
  ps) echo 0123456789ab ;;
  run) exit 125 ;;
esac
"""


def test_database_container_is_removed_with_its_volume(tmp_path: Path) -> None:
    """GIVEN a container left behind, WHEN the script starts and ends, THEN each removal takes the volume."""
    stub = tmp_path / "docker"
    stub.write_text(DOCKER_STUB, encoding="utf-8")
    stub.chmod(0o755)
    log = tmp_path / "docker.log"
    env = dict(os.environ)
    env["PATH"] = str(tmp_path) + os.pathsep + os.environ["PATH"]
    env["STUB_DOCKER_LOG"] = str(log)
    assert shutil.which("docker", path=env["PATH"]) == str(stub), "docker is not the stub"

    process = subprocess.run(  # noqa: S603 - fixed argv, no shell; docker is a stub
        [str(SCRIPT), "backend"], env=env, capture_output=True, text=True, timeout=60, check=False
    )

    assert process.returncode == 125, process.stdout + process.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    started = next(i for i, call in enumerate(calls) if call.startswith("run "))
    removals = [i for i, call in enumerate(calls) if call.startswith("rm ")]
    assert [i < started for i in removals] == [True, False], calls
    assert {calls[i] for i in removals} == {"rm -f -v become-e2e-db"}
