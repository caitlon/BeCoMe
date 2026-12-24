"""The one configuration that satisfies every deploy invariant of ``api.config.Settings``.

A new invariant gets its value here. The values are placeholders, and nothing connects to them.
"""

import json
from pathlib import Path
from typing import Any

import pytest

# As keyword arguments of ``Settings``.
DEPLOY_SETTINGS: dict[str, Any] = {
    "secret_key": "a-sufficiently-strong-secret-value",  # pragma: allowlist secret
    "database_url": "postgresql://user:pass@host:5432/db",  # pragma: allowlist secret
    "migration_database_url": "postgresql://migrator:pass@host:5432/db",  # pragma: allowlist secret
    "redis_url": "redis://localhost:6379/0",
    "cloudflare_origin_secret": "an-origin-verify-secret",  # pragma: allowlist secret
    "cors_origins": ["https://app.example.com"],
    "frontend_base_url": "https://app.example.com",
    "email_provider": "http",
    "email_api_key": "a-resend-api-key",  # pragma: allowlist secret
    "turnstile_enabled": True,
    "turnstile_secret_key": "a-turnstile-secret",  # pragma: allowlist secret
    "turnstile_hostnames": ["app.example.com"],
}

# The same values as environment variables of the prod profile. ``None`` removes a variable.
PROD_ENV: dict[str, str | None] = {
    "APP_ENV": "prod",
    "DEBUG": None,
    **{
        name.upper(): value if isinstance(value, str) else json.dumps(value)
        for name, value in DEPLOY_SETTINGS.items()
    },
}


def set_prod_env(monkeypatch: pytest.MonkeyPatch, directory: Path, **changes: str | None) -> None:
    """Set the environment of a valid production service, with the given changes.

    ``Settings`` also reads a ``.env`` from the working directory, so the test moves to a
    directory without one.

    :param monkeypatch: The ``monkeypatch`` fixture, which undoes all of it.
    :param directory: Directory to work in, usually ``tmp_path``.
    :param changes: Variables to add or replace; ``None`` removes one.
    """
    monkeypatch.chdir(directory)
    for name, value in (PROD_ENV | changes).items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
