"""Alembic migration environment for the BeCoMe database.

The database URL is resolved in this order: a direct ``ALEMBIC_DATABASE_URL``
override (handy for ad-hoc runs against one specific database), then application
settings: ``migration_database_url`` (the privileged role used for DDL), falling
back to ``database_url``. This keeps migrations and the running application aimed
at the same database while allowing a separate privileged connection for schema
changes.

A PostgreSQL connection gets the same libpq arguments as the application engine,
minus its session timeouts, which would cut a long data migration short. Its TLS mode
comes from :func:`api.db.engine.database_sslmode`, so a deployed run never falls back
to clear text.

An online PostgreSQL run loads the application settings even when ``ALEMBIC_DATABASE_URL`` names the
database, so that the deploy rule applies to an override too. An ad-hoc run therefore needs the
variables ``Settings`` requires, such as ``SECRET_KEY``, which a local ``.env`` provides.
"""

import os
from logging.config import fileConfig
from typing import Literal

from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlalchemy.engine import make_url
from sqlmodel import SQLModel
from sqlmodel.sql.sqltypes import UTCDateTime

from api.config import get_settings
from api.db import models  # noqa: F401, imported so tables register on SQLModel.metadata
from api.db.engine import postgres_connect_args

config = context.config

if config.config_file_name is not None:
    # The default would disable every logger that already exists and is not named in
    # alembic.ini, which in a process that imported the app means all of api.*.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = SQLModel.metadata


def _database_url() -> str:
    """Resolve the database URL Alembic should migrate.

    :return: A direct ``ALEMBIC_DATABASE_URL`` override when set, otherwise the
        privileged ``migration_database_url`` or the runtime ``database_url``.
    """
    # The one deliberate env read outside api/config.py: the override the docstring names.
    override = os.environ.get("ALEMBIC_DATABASE_URL")  # noqa: TID251
    if override:
        return override
    settings = get_settings()
    return settings.migration_database_url or settings.database_url


def _render_item(type_: str, obj: object, autogen_context: object) -> str | Literal[False]:
    """Render SQLModel column types as plain SQLAlchemy types.

    For DDL ``UTCDateTime`` is ``sa.DateTime(timezone=True)`` and ``AutoString`` is
    ``sa.String``, so rendering them directly keeps generated migrations free of a
    ``sqlmodel`` import that linters would strip (leaving an undefined name).
    """
    if type_ == "type" and isinstance(obj, UTCDateTime):
        return "sa.DateTime(timezone=True)"
    if type_ == "type" and obj.__class__.__module__.startswith("sqlmodel"):
        length = getattr(obj, "length", None)
        return f"sa.String(length={length})" if length else "sa.String()"
    return False


def run_migrations_offline() -> None:
    """Run migrations in offline mode (emit SQL without a live DBAPI connection)."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        render_item=_render_item,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in online mode against a live connection."""
    section = config.get_section(config.config_ini_section, {})
    url = _database_url()
    section["sqlalchemy.url"] = url
    connect_args: dict[str, object] = {}
    if make_url(url).get_backend_name() == "postgresql":
        # Settings are read here even when ALEMBIC_DATABASE_URL names the database, on
        # purpose: the deploy guard in database_sslmode must apply to an override set on a
        # deployed service, and a run where Settings cannot load fails loudly instead of
        # connecting without the profile. No statement_timeout: it would cut a long
        # data migration.
        settings = get_settings()
        connect_args = postgres_connect_args(
            url, settings, application_name=f"become-{settings.environment.value}-migrations"
        )
    connectable = engine_from_config(
        section, prefix="sqlalchemy.", poolclass=pool.NullPool, connect_args=connect_args
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            render_as_batch=connection.dialect.name == "sqlite",
            render_item=_render_item,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
