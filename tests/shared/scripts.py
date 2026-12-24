"""Imports the repository's scripts, whose directories are not packages.

Kept apart from ``tests/shared/helpers.py``, which imports the API and its packages, because most
of the scripts need neither.
"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

_REPO_ROOT = Path(__file__).resolve().parents[2]


def load_script(path: str, name: str | None = None) -> ModuleType:
    """Import a script by its path and register it in ``sys.modules``.

    :param path: Path of the script from the repository root, such as ``scripts/docs/toc.py``.
    :param name: Name to import it under; the file name without its suffix when omitted.
    :return: The imported module.
    """
    name = name or Path(path).stem
    spec = importlib.util.spec_from_file_location(name, _REPO_ROOT / path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # A dataclass looks its own module up there while the script is still being imported.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
