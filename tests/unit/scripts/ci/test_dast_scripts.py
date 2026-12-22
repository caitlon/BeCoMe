"""Unit tests for the DAST helpers: the database check, the ZAP exclusions and the control app."""

import importlib.util
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from fastapi import FastAPI

from api import main as api_main

ROOT = Path(__file__).resolve().parents[4]
FAULT_PATH = "/api/v1/dast-control/fault"
PASSWORD = "do-not-print-this-password"  # pragma: allowlist secret
CREDENTIALS = f"dastuser:{PASSWORD}"
SERVER = f"postgresql://{CREDENTIALS}@localhost/become"
CONFIG = """
[[operations]]
include-name = "DELETE /disabled"
enabled = false

[[operations]]
include-name = "GET /enabled"
enabled = true

[[operations]]
include-name = "PUT /unstated"

[[operations]]
include-name = "POST /kept"
enabled = false
"""


def _load(name: str) -> ModuleType:
    """Import a script of `.github/dast/` by path, since the directory is not a package."""
    spec = importlib.util.spec_from_file_location(
        f"dast_{name}", ROOT / ".github" / "dast" / f"{name}.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dast_fixtures = _load("fixtures")
zap_spec = _load("make_zap_spec")


def _operations(app: FastAPI) -> set[tuple[str, str]]:
    """List the method and path pairs of an application's OpenAPI document."""
    return {(method, path) for path, item in app.openapi()["paths"].items() for method in item}


def _route_paths(app: FastAPI) -> set[str]:
    """List the paths registered on an application, past any cached OpenAPI document."""
    return {getattr(route, "path", "") for route in app.routes}


def _configure_database(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    """Make the fixtures script see the given database URL."""
    monkeypatch.setattr(dast_fixtures, "get_settings", lambda: SimpleNamespace(database_url=url))


@pytest.mark.parametrize(
    "host",
    ["localhost", "localhost:5432", "127.0.0.1", "127.0.0.1:5432"],
    ids=["localhost", "localhost-port", "loopback", "loopback-port"],
)
def test_a_local_database_is_accepted(monkeypatch: pytest.MonkeyPatch, host: str) -> None:
    """A database on this machine lets the script go on."""
    _configure_database(monkeypatch, f"postgresql://{CREDENTIALS}@{host}/become")

    dast_fixtures.require_local_database()


@pytest.mark.parametrize(
    "url",
    [
        f"postgresql://{CREDENTIALS}@db.example.test/become",
        f"postgresql://{CREDENTIALS}@localhost.example.test/become",
        f"{SERVER}?host=db.example.test",
        f"{SERVER}?hostaddr=192.0.2.10",
        f"{SERVER}?service=elsewhere",
        "postgresql:///become",
        "sqlite:///./become.db",
    ],
    ids=[
        "other-host",
        "localhost-prefix",
        "host-query",
        "hostaddr-query",
        "service-query",
        "no-host",
        "sqlite",
    ],
)
def test_any_other_database_is_refused_without_printing_it(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    """The script stops, and its message carries no part of the URL."""
    _configure_database(monkeypatch, url)

    with pytest.raises(SystemExit) as stop:
        dast_fixtures.require_local_database()

    message = str(stop.value.code)
    assert "refusing to run" in message
    for part in (url, PASSWORD, "dastuser", "example.test", "192.0.2.10", "elsewhere", "become"):
        assert part not in message


def test_every_switched_off_operation_exists_in_the_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """A renamed route cannot silently drop out of the exclusions."""
    monkeypatch.setattr(zap_spec, "KEPT_OPERATIONS", frozenset())

    switched_off = zap_spec.excluded_operations()

    assert switched_off
    assert switched_off - _operations(api_main.create_app()) == set()


def test_kept_operations_are_switched_off_in_the_config_yet_scanned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scan keeps only operations the configuration would otherwise drop."""
    kept = zap_spec.KEPT_OPERATIONS
    excluded = zap_spec.excluded_operations()
    monkeypatch.setattr(zap_spec, "KEPT_OPERATIONS", frozenset())
    switched_off = zap_spec.excluded_operations()

    assert kept
    assert kept <= switched_off
    assert kept & excluded == set()


def test_only_disabled_entries_that_are_not_kept_are_excluded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An enabled, unstated or kept entry stays in the scan."""
    config = tmp_path / "schemathesis.toml"
    config.write_text(CONFIG)
    monkeypatch.setattr(zap_spec, "KEPT_OPERATIONS", frozenset({("post", "/kept")}))

    assert zap_spec.excluded_operations(config) == {("delete", "/disabled")}


def test_the_control_app_alone_has_the_planted_route(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fault exists in the control app and in no application built the normal way."""
    shared = api_main.app
    # control_app.py adds its route to the app it imports from api.main, which is otherwise
    # the one object every test in this worker shares.
    monkeypatch.setattr(api_main, "app", api_main.create_app())

    control = _load("control_app")

    assert ("get", FAULT_PATH) in _operations(control.app)
    assert ("get", FAULT_PATH) not in _operations(api_main.create_app())
    assert FAULT_PATH in _route_paths(control.app)
    assert FAULT_PATH not in _route_paths(shared)
