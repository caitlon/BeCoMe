"""Turns a test's tree into a git checkout, for code that lists the files git tracks."""

import os
import shutil
import subprocess
from pathlib import Path


def track_files(root: Path) -> None:
    """Make root a git repository, if it is not one yet, and add every file that is not ignored.

    Git runs without the user's and the machine's configuration and without any ``GIT_*``
    variable, so a global ignore file cannot drop a file of the test and a ``GIT_DIR`` set
    by a hook cannot point the command at another repository.

    :param root: The folder that becomes the repository root.
    """
    git = shutil.which("git")
    assert git, "git is not installed"
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    for args in (("init", "--quiet"), ("-c", f"core.excludesFile={os.devnull}", "add", "--all")):
        # S603 is safe here: git's own resolved path and fixed arguments, no shell.
        subprocess.run(  # noqa: S603
            [git, "-C", str(root), *args], check=True, capture_output=True, env=env
        )
