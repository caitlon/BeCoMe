"""The real-app builders of ``route_table.py`` leave the process as they found it."""

import os
import subprocess
import sys
from pathlib import Path

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]

# Run in a fresh interpreter, so ``api.main`` is first imported by the build itself, the case
# where module state built at import could take the deploy settings and keep them. The
# suite's network guard is installed first, so a remote connection fails the probe here too.
_PROBE = """
from tests import network_guard

network_guard.install()

from tests.unit.api.route_table import deployed_real_app

deployed_real_app()

from api.middleware.rate_limit import limiter

print(limiter.enabled)
"""


def test_the_deployed_build_leaves_the_rate_limiter_on_the_callers_settings(tmp_path) -> None:
    """
    GIVEN a fresh interpreter under the suite's environment, where TESTING switches the
        rate limiter off
    WHEN the first import of the app happens inside deployed_real_app()
    THEN the module-level limiter is still built from the caller's settings, not the deploy's
    """
    # GIVEN
    env = {**os.environ, "TESTING": "1", "PYTHONPATH": str(_REPOSITORY_ROOT)}

    # WHEN
    result = subprocess.run(  # noqa: S603 - the interpreter and a fixed script
        [sys.executable, "-c", _PROBE],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    # THEN
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip().splitlines()[-1] == "False", result.stdout
