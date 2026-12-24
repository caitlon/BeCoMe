"""Tests for how ``migrations/env.py`` writes column types into a generated migration.

``migrations/env.py`` runs as a script, so the function is taken from the call that hands it
to Alembic. Offline mode is used and the run stops there: no connection is made.
"""

from pathlib import Path
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlmodel.sql.sqltypes import AutoString, UTCDateTime

_REPO_ROOT = Path(__file__).resolve().parents[4]


class _ConfiguredError(Exception):
    """Raised by the patched ``configure`` once its arguments are recorded."""


@pytest.fixture
def render_item(monkeypatch: pytest.MonkeyPatch):
    """Return the ``render_item`` hook the migration environment configures Alembic with."""
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", "postgresql://u:p@localhost:5432/app")
    with (
        patch(
            "alembic.runtime.environment.EnvironmentContext.configure",
            autospec=True,
            side_effect=_ConfiguredError,
        ) as configure,
        pytest.raises(_ConfiguredError),
    ):
        command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head", sql=True)
    return configure.call_args.kwargs["render_item"]


@pytest.mark.parametrize(
    ("column_type", "rendered"),
    [
        pytest.param(UTCDateTime(), "sa.DateTime(timezone=True)", id="utc-datetime"),
        pytest.param(AutoString(), "sa.String()", id="string"),
        pytest.param(AutoString(length=255), "sa.String(length=255)", id="string-with-length"),
        pytest.param(sa.Integer(), False, id="plain-sqlalchemy-type"),
    ],
)
def test_a_column_type_renders_without_a_sqlmodel_name(render_item, column_type, rendered):
    """A generated migration names SQLAlchemy types only."""
    assert render_item("type", column_type, None) == rendered
