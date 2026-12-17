"""Tests for the connect arguments the Alembic environment hands to the driver.

``migrations/env.py`` runs as a script on every ``command.upgrade``, so these tests
patch ``sqlalchemy.engine_from_config`` to record its call and stop there: no
connection is made and no database is touched.
"""

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from alembic import command
from alembic.config import Config

from api.config import Environment, Settings
from tests.shared.helpers import postgres_settings

_REPO_ROOT = Path(__file__).resolve().parents[4]
_REMOTE = "postgresql://u:p@db.internal:5432/app"
_LOCALHOST = "postgresql://u:p@localhost:5432/app"


class _EngineReachedError(Exception):
    """Raised by the patched ``engine_from_config`` once its arguments are recorded."""


def _run_upgrade(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, override_url: str | None
) -> tuple[tuple[Any, ...], dict[str, Any]]:
    """Run ``alembic upgrade head`` up to the engine creation and return that call.

    :param monkeypatch: Pytest monkeypatch fixture.
    :param settings: Settings the migration environment reads.
    :param override_url: Value for ``ALEMBIC_DATABASE_URL``, or None to leave it unset.
    :return: Positional and keyword arguments ``engine_from_config`` received.
    """
    if override_url is None:
        monkeypatch.delenv("ALEMBIC_DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", override_url)
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    with (
        patch("api.config.get_settings", return_value=settings),
        patch("sqlalchemy.engine_from_config", side_effect=_EngineReachedError) as mock_engine,
        pytest.raises(_EngineReachedError),
    ):
        command.upgrade(config, "head")
    return mock_engine.call_args.args, mock_engine.call_args.kwargs


class TestMigrationConnectArgs:
    """The migrations connect the way the application does, without its timeouts."""

    @pytest.fixture(autouse=True)
    def _no_dotenv(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        """Keep the repository's real .env out of the Settings built by a test."""
        monkeypatch.chdir(tmp_path)

    def test_deployed_run_requires_tls_and_carries_the_shared_arguments(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A deployed run gets require, a tagged session and keepalives, but no options."""
        # GIVEN: the production profile and a remote URL with no sslmode
        settings = postgres_settings(
            Environment.PROD, testing=False, railway_environment_name=None, database_url=_REMOTE
        )

        # WHEN
        args, kwargs = _run_upgrade(monkeypatch, settings, _REMOTE)

        # THEN
        connect_args = kwargs["connect_args"]
        assert connect_args["sslmode"] == "require"
        assert "options" not in connect_args
        assert connect_args["application_name"] == "become-prod-migrations"
        assert connect_args["connect_timeout"] == 10
        assert connect_args["keepalives"] == 1
        assert connect_args["keepalives_idle"] == 30
        assert connect_args["keepalives_interval"] == 10
        assert connect_args["keepalives_count"] == 5
        assert args[0]["sqlalchemy.url"] == _REMOTE

    def test_deployed_override_with_a_weak_sslmode_is_raised_to_require(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An ALEMBIC_DATABASE_URL asking for prefer does not weaken a deployed run."""
        # GIVEN: the production profile and an override asking for prefer
        settings = postgres_settings(
            Environment.PROD, testing=False, railway_environment_name=None, database_url=_REMOTE
        )

        # WHEN
        _, kwargs = _run_upgrade(monkeypatch, settings, f"{_REMOTE}?sslmode=prefer")

        # THEN
        assert kwargs["connect_args"]["sslmode"] == "require"

    def test_laptop_override_keeps_verify_full_and_the_root_certificate(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A verifying mode in the override is obeyed and the URL keeps sslrootcert."""
        # GIVEN: a laptop profile and an override naming verify-full and a root certificate
        url = f"{_REMOTE}?sslmode=verify-full&sslrootcert=/x/root.crt"
        settings = postgres_settings(
            Environment.DEV, testing=False, railway_environment_name=None, database_url=_LOCALHOST
        )

        # WHEN
        args, kwargs = _run_upgrade(monkeypatch, settings, url)

        # THEN
        assert kwargs["connect_args"]["sslmode"] == "verify-full"
        assert "sslrootcert=/x/root.crt" in args[0]["sqlalchemy.url"]

    def test_the_migrated_url_is_judged_not_the_application_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A remote override is held to TLS even when the application URL is local."""
        # GIVEN: a laptop profile whose application URL is local and a remote override with
        # no sslmode
        settings = postgres_settings(
            Environment.DEV, testing=False, railway_environment_name=None, database_url=_LOCALHOST
        )

        # WHEN
        _, kwargs = _run_upgrade(monkeypatch, settings, _REMOTE)

        # THEN: the rule saw the remote host the migration connects to, not the local one
        assert kwargs["connect_args"]["sslmode"] == "require"

    def test_testing_run_on_a_local_database_prefers_tls(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A test run against a loopback host only prefers TLS, as the engine does."""
        # GIVEN: the testing profile and a localhost URL
        settings = postgres_settings(
            Environment.TEST, testing=True, railway_environment_name=None, database_url=_LOCALHOST
        )

        # WHEN
        _, kwargs = _run_upgrade(monkeypatch, settings, _LOCALHOST)

        # THEN
        assert kwargs["connect_args"]["sslmode"] == "prefer"

    def test_settings_url_is_used_when_there_is_no_override(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without an override the privileged migration URL is the one connected, over TLS."""
        # GIVEN: a deployed profile whose migration URL is remote and whose app URL is local
        settings = postgres_settings(
            Environment.PROD,
            testing=False,
            railway_environment_name=None,
            database_url=_LOCALHOST,
        ).model_copy(update={"migration_database_url": _REMOTE})

        # WHEN
        args, kwargs = _run_upgrade(monkeypatch, settings, None)

        # THEN
        assert args[0]["sqlalchemy.url"] == _REMOTE
        assert kwargs["connect_args"]["sslmode"] == "require"

    def test_sqlite_run_gets_no_postgres_arguments(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A SQLite URL reaches the driver without libpq arguments."""
        # GIVEN: a laptop profile and a SQLite override
        settings = postgres_settings(
            Environment.DEV, testing=False, railway_environment_name=None, database_url=_LOCALHOST
        )

        # WHEN
        _, kwargs = _run_upgrade(monkeypatch, settings, "sqlite:///:memory:")

        # THEN
        assert not kwargs.get("connect_args")
