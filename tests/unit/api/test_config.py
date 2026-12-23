"""Tests for application configuration."""

from typing import ClassVar

import pytest
from pydantic import ValidationError

import api.config as config_module
from api.config import Environment, Settings
from api.schemas.assistant import MAX_HISTORY_ENTRIES, MAX_MESSAGE_CHARS


def _configure_prod(monkeypatch, tmp_path) -> None:
    """Set a fully valid production environment; each test then weakens one part."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://migrator:pass@host:5432/db")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("CLOUDFLARE_ORIGIN_SECRET", "an-origin-verify-secret")
    monkeypatch.setenv("CORS_ORIGINS", '["https://app.example.com"]')
    monkeypatch.setenv("FRONTEND_BASE_URL", "https://app.example.com")
    monkeypatch.setenv("EMAIL_PROVIDER", "http")
    monkeypatch.setenv("EMAIL_API_KEY", "a-resend-api-key")
    monkeypatch.setenv("DEBUG", "false")
    monkeypatch.setenv("TURNSTILE_ENABLED", "true")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "a-turnstile-secret")
    monkeypatch.setenv("TURNSTILE_HOSTNAMES", '["app.example.com"]')


class TestStorageEnabled:
    """Tests for the storage_enabled property."""

    _BUCKET: ClassVar[dict[str, str]] = {
        "bucket_name": "become-photos",
        "bucket_endpoint": "https://storage.railway.app",
        "bucket_access_key_id": "key",
        "bucket_secret_access_key": "secret",
    }

    def test_returns_true_when_all_bucket_vars_set(self):
        """
        GIVEN Settings with all four bucket variables configured
        WHEN storage_enabled is accessed
        THEN it returns True
        """
        # GIVEN
        settings = Settings(secret_key="test-secret-key", **self._BUCKET)

        # WHEN/THEN
        assert settings.storage_enabled is True

    def test_returns_false_when_endpoint_missing(self):
        """
        GIVEN Settings missing the bucket endpoint
        WHEN storage_enabled is accessed
        THEN it returns False
        """
        # GIVEN
        settings = Settings(
            secret_key="test-secret-key",
            **{**self._BUCKET, "bucket_endpoint": None},
        )

        # WHEN/THEN
        assert settings.storage_enabled is False

    def test_returns_false_when_credentials_missing(self):
        """
        GIVEN Settings with only the bucket name and endpoint set
        WHEN storage_enabled is accessed
        THEN it returns False
        """
        # GIVEN
        settings = Settings(
            secret_key="test-secret-key",
            bucket_name="become-photos",
            bucket_endpoint="https://storage.railway.app",
        )

        # WHEN/THEN
        assert settings.storage_enabled is False

    def test_returns_false_when_unconfigured(self):
        """
        GIVEN Settings with no bucket variables
        WHEN storage_enabled is accessed
        THEN it returns False
        """
        # GIVEN
        settings = Settings(secret_key="test-secret-key")

        # WHEN/THEN
        assert settings.storage_enabled is False


class TestEmailEnabled:
    """Tests for email settings defaults and the email_enabled property."""

    @pytest.fixture(autouse=True)
    def _isolate_email_env(self, monkeypatch, tmp_path):
        """Isolate from the local .env file and any EMAIL_* process variables.

        Without this, a developer's local .env (which may set EMAIL_PROVIDER and
        EMAIL_API_KEY for real sending) leaks into these default-value tests and
        breaks them, even though CI, which has no .env, stays green.
        """
        monkeypatch.chdir(tmp_path)
        for var in (
            "EMAIL_PROVIDER",
            "EMAIL_API_KEY",
            "EMAIL_FROM",
            "EMAIL_FROM_NAME",
            "FRONTEND_BASE_URL",
        ):
            monkeypatch.delenv(var, raising=False)

    def test_email_provider_defaults_to_console(self):
        """
        GIVEN Settings without an explicit email provider
        WHEN constructed
        THEN email_provider defaults to "console"
        """
        # GIVEN/WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.email_provider == "console"

    def test_token_ttl_defaults_to_60_minutes(self):
        """
        GIVEN Settings without an explicit reset-token TTL
        WHEN constructed
        THEN password_reset_token_ttl_minutes defaults to 60
        """
        # GIVEN/WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.password_reset_token_ttl_minutes == 60

    def test_verification_token_ttl_defaults_to_24_hours(self):
        """
        GIVEN Settings without an explicit verification-token TTL
        WHEN constructed
        THEN email_verification_token_ttl_hours defaults to 24
        """
        # GIVEN/WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.email_verification_token_ttl_hours == 24

    def test_returns_false_for_console_provider(self):
        """
        GIVEN the default console email provider
        WHEN email_enabled is accessed
        THEN it returns False (console never counts as a real send)
        """
        # GIVEN
        settings = Settings(secret_key="test-secret-key")

        # WHEN/THEN
        assert settings.email_enabled is False

    def test_returns_false_for_http_without_api_key(self):
        """
        GIVEN the http email provider but no API key
        WHEN email_enabled is accessed
        THEN it returns False
        """
        # GIVEN
        settings = Settings(secret_key="test-secret-key", email_provider="http")

        # WHEN/THEN
        assert settings.email_enabled is False

    def test_returns_true_for_http_with_api_key(self):
        """
        GIVEN the http email provider with an API key set
        WHEN email_enabled is accessed
        THEN it returns True
        """
        # GIVEN
        settings = Settings(
            secret_key="test-secret-key",
            email_provider="http",
            email_api_key="re_test_key",
        )

        # WHEN/THEN
        assert settings.email_enabled is True


class TestEmailPolicySettings:
    """Tests for the registration email-address policy kill switches."""

    def test_disposable_email_blocking_defaults_to_enabled(self):
        """
        GIVEN Settings without an explicit override
        WHEN constructed
        THEN disposable_email_blocking_enabled defaults to True
        """
        # GIVEN/WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.disposable_email_blocking_enabled is True

    def test_mx_check_defaults_to_enabled(self):
        """
        GIVEN Settings without an explicit override
        WHEN constructed
        THEN mx_check_enabled defaults to True
        """
        # GIVEN/WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.mx_check_enabled is True

    def test_disposable_email_blocking_can_be_disabled_via_env(self, monkeypatch, tmp_path):
        """
        GIVEN DISPOSABLE_EMAIL_BLOCKING_ENABLED=false in the environment
        WHEN Settings is constructed
        THEN the kill switch is off, with no code deploy required
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("DISPOSABLE_EMAIL_BLOCKING_ENABLED", "false")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.disposable_email_blocking_enabled is False

    def test_mx_check_can_be_disabled_via_env(self, monkeypatch, tmp_path):
        """
        GIVEN MX_CHECK_ENABLED=false in the environment
        WHEN Settings is constructed
        THEN the kill switch is off, with no code deploy required
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("MX_CHECK_ENABLED", "false")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.mx_check_enabled is False


class TestTurnstileSettings:
    """Tests for the Cloudflare Turnstile bot-check settings."""

    @pytest.fixture(autouse=True)
    def _isolate_turnstile_env(self, monkeypatch, tmp_path):
        """Isolate from the local .env file and any TURNSTILE_* process variables.

        A developer running the widget locally has these set, and the repository .env
        carries the secret; either would leak into the default-value tests below and
        break them, while CI, which has no .env, stayed green.
        """
        monkeypatch.chdir(tmp_path)
        for var in ("TURNSTILE_ENABLED", "TURNSTILE_SECRET_KEY", "TURNSTILE_HOSTNAMES"):
            monkeypatch.delenv(var, raising=False)

    def test_turnstile_is_off_by_default(self):
        """
        GIVEN Settings without an explicit override
        WHEN constructed
        THEN the bot check is off, so a clone needs no widget to run the app or the suite
        """
        # GIVEN/WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.turnstile_enabled is False
        assert settings.turnstile_secret_key == ""
        assert settings.turnstile_hostnames == []

    def test_reads_the_switch_and_secret_from_the_environment(self, monkeypatch, tmp_path):
        """
        GIVEN TURNSTILE_ENABLED and TURNSTILE_SECRET_KEY in the environment
        WHEN Settings is constructed
        THEN both are picked up, so the check is a variable change rather than a deploy
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("TURNSTILE_ENABLED", "true")
        monkeypatch.setenv("TURNSTILE_SECRET_KEY", "a-turnstile-secret")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.turnstile_enabled is True
        assert settings.turnstile_secret_key == "a-turnstile-secret"

    def test_reads_the_hostname_list_as_a_json_array(self, monkeypatch, tmp_path):
        """
        GIVEN TURNSTILE_HOSTNAMES holding a JSON array
        WHEN Settings is constructed
        THEN it parses into a list, the same shape CORS_ORIGINS uses
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("TURNSTILE_HOSTNAMES", '["www.becomify.app", "becomify.app"]')

        # WHEN
        settings = Settings()

        # THEN
        assert settings.turnstile_hostnames == ["www.becomify.app", "becomify.app"]


class TestEnvironmentResolution:
    """Tests for APP_ENV profile resolution."""

    def test_defaults_to_dev_when_app_env_unset(self, monkeypatch, tmp_path):
        """
        GIVEN APP_ENV is not set in the environment
        WHEN Settings is constructed
        THEN the development profile is selected
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("APP_ENV", raising=False)
        monkeypatch.delenv("ENVIRONMENT", raising=False)
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.environment is Environment.DEV

    def test_reads_profile_from_app_env(self, monkeypatch, tmp_path):
        """
        GIVEN APP_ENV is set to a valid profile name
        WHEN Settings is constructed
        THEN the matching profile is selected
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "prod")
        monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
        monkeypatch.setenv("CLOUDFLARE_ORIGIN_SECRET", "an-origin-verify-secret")
        monkeypatch.setenv("CORS_ORIGINS", '["https://app.example.com"]')
        monkeypatch.setenv("FRONTEND_BASE_URL", "https://app.example.com")
        monkeypatch.setenv("EMAIL_PROVIDER", "http")
        monkeypatch.setenv("EMAIL_API_KEY", "a-resend-api-key")
        monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://migrator:pass@host:5432/db")
        monkeypatch.setenv("TURNSTILE_ENABLED", "true")
        monkeypatch.setenv("TURNSTILE_SECRET_KEY", "a-turnstile-secret")
        monkeypatch.setenv("TURNSTILE_HOSTNAMES", '["app.example.com"]')

        # WHEN
        settings = Settings()

        # THEN
        assert settings.environment is Environment.PROD

    def test_invalid_app_env_raises(self, monkeypatch, tmp_path):
        """
        GIVEN APP_ENV holds a value outside the enum
        WHEN Settings is constructed
        THEN the error names the variable and the profiles
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "bogus")
        monkeypatch.setenv("SECRET_KEY", "irrelevant")

        # WHEN/THEN
        with pytest.raises(ValueError, match="APP_ENV must be one of dev, test, prod"):
            Settings()

    def test_testing_flag_reads_testing_var(self, monkeypatch, tmp_path):
        """
        GIVEN the TESTING variable is truthy
        WHEN Settings is constructed
        THEN the testing flag is True regardless of profile
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("TESTING", "1")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.testing is True

    def test_rejects_environment_var_without_app_env(self, monkeypatch, tmp_path):
        """
        GIVEN ENVIRONMENT is set but APP_ENV is not
        WHEN Settings is constructed
        THEN the error points the operator at APP_ENV
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("APP_ENV", raising=False)
        monkeypatch.setenv("ENVIRONMENT", "prod")
        monkeypatch.setenv("SECRET_KEY", "irrelevant")

        # WHEN/THEN
        with pytest.raises(config_module.SettingsError, match="with APP_ENV, not ENVIRONMENT"):
            Settings()


class TestEnvFileLayering:
    """Tests for base plus per-profile dotenv layering."""

    def test_profile_file_overrides_base_env(self, monkeypatch, tmp_path):
        """
        GIVEN a base .env and a profile .env.dev that both set DATABASE_URL
        WHEN Settings is constructed under the dev profile
        THEN the profile value overrides the base value
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        (tmp_path / ".env").write_text(
            "DATABASE_URL=postgresql://base/db\nSECRET_KEY=base-secret\n"
        )
        (tmp_path / ".env.dev").write_text("DATABASE_URL=postgresql://override/db\n")
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("SECRET_KEY", raising=False)

        # WHEN
        settings = Settings()

        # THEN
        assert settings.database_url == "postgresql://override/db"
        assert settings.secret_key == "base-secret"


class TestProductionInvariants:
    """Tests for production safety validation."""

    def test_rejects_insecure_secret_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN the production profile with a default secret key
        WHEN Settings is constructed
        THEN validation fails
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "prod")
        monkeypatch.setenv("SECRET_KEY", "changeme")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")

        # WHEN/THEN
        with pytest.raises(ValidationError):
            Settings()

    def test_rejects_sqlite_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN the production profile with a SQLite database URL
        WHEN Settings is constructed
        THEN validation fails
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "prod")
        monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
        monkeypatch.setenv("DATABASE_URL", "sqlite:///./prod.db")

        # WHEN/THEN
        with pytest.raises(ValidationError):
            Settings()

    def test_accepts_strong_secret_and_postgres(self, monkeypatch, tmp_path):
        """
        GIVEN the production profile with a strong secret and PostgreSQL
        WHEN Settings is constructed
        THEN validation passes
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "prod")
        monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
        monkeypatch.setenv("CLOUDFLARE_ORIGIN_SECRET", "an-origin-verify-secret")
        monkeypatch.setenv("CORS_ORIGINS", '["https://app.example.com"]')
        monkeypatch.setenv("FRONTEND_BASE_URL", "https://app.example.com")
        monkeypatch.setenv("EMAIL_PROVIDER", "http")
        monkeypatch.setenv("EMAIL_API_KEY", "a-resend-api-key")
        monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://migrator:pass@host:5432/db")
        monkeypatch.setenv("TURNSTILE_ENABLED", "true")
        monkeypatch.setenv("TURNSTILE_SECRET_KEY", "a-turnstile-secret")
        monkeypatch.setenv("TURNSTILE_HOSTNAMES", '["app.example.com"]')

        # WHEN
        settings = Settings()

        # THEN
        assert settings.environment is Environment.PROD

    def test_rejects_missing_redis_url_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN the production profile with no REDIS_URL
        WHEN Settings is constructed
        THEN validation fails
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "prod")
        monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")
        monkeypatch.delenv("REDIS_URL", raising=False)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="redis_url is required"):
            Settings()

    def test_rejects_missing_cloudflare_secret_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN the production profile with no CLOUDFLARE_ORIGIN_SECRET
        WHEN Settings is constructed
        THEN validation fails so the client IP cannot be spoofed at the origin
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "prod")
        monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
        monkeypatch.delenv("CLOUDFLARE_ORIGIN_SECRET", raising=False)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="cloudflare_origin_secret"):
            Settings()

    def test_previous_cloudflare_secret_is_empty_outside_a_rotation(self, monkeypatch, tmp_path):
        """
        GIVEN the production profile with no CLOUDFLARE_ORIGIN_SECRET_PREVIOUS
        WHEN Settings is constructed
        THEN the previous secret is empty, so only the current one is accepted
        """
        # GIVEN
        _configure_prod(monkeypatch, tmp_path)
        monkeypatch.delenv("CLOUDFLARE_ORIGIN_SECRET_PREVIOUS", raising=False)

        # WHEN
        settings = Settings()

        # THEN
        assert settings.cloudflare_origin_secret_previous == ""

    def test_rejects_short_secret_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN the production profile with a short secret not in the blocklist
        WHEN Settings is constructed
        THEN validation fails
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "prod")
        monkeypatch.setenv("SECRET_KEY", "short-but-not-listed")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")

        # WHEN/THEN
        with pytest.raises(ValidationError):
            Settings()

    def test_rejects_localhost_cors_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN the production profile with only localhost CORS origins
        WHEN Settings is constructed
        THEN validation fails so a forgotten frontend origin is caught at boot
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "prod")
        monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
        monkeypatch.setenv("CLOUDFLARE_ORIGIN_SECRET", "an-origin-verify-secret")
        monkeypatch.setenv("CORS_ORIGINS", '["http://localhost:3000"]')

        # WHEN/THEN
        with pytest.raises(ValidationError, match="cors_origins"):
            Settings()

    def test_rejects_loopback_frontend_base_url_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN a fully configured production profile still on the default frontend URL
        WHEN Settings is constructed
        THEN validation fails, so a deploy cannot mail activation links to localhost
        """
        # GIVEN
        _configure_prod(monkeypatch, tmp_path)
        monkeypatch.setenv("FRONTEND_BASE_URL", "http://localhost:5173")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="frontend_base_url"):
            Settings()

    def test_rejects_unparseable_frontend_base_url_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN a production profile whose frontend URL has no host at all
        WHEN Settings is constructed
        THEN validation fails, since a hostless value builds links to nowhere
        """
        # GIVEN
        _configure_prod(monkeypatch, tmp_path)
        monkeypatch.setenv("FRONTEND_BASE_URL", "app.example.com")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="frontend_base_url"):
            Settings()

    @pytest.mark.parametrize(
        ("variable", "value"),
        [
            ("FRONTEND_BASE_URL", "https://[value-sentinel]/"),
            ("CORS_ORIGINS", '["https://[value-sentinel]"]'),
            ("ASSISTANT_ANSWER_LLM_BASE_URL", "https://[value-sentinel]/v1"),
        ],
    )
    def test_a_url_the_parser_refuses_is_named_without_its_value(
        self, monkeypatch, tmp_path, variable, value
    ):
        """
        GIVEN a production profile with a URL whose host the standard library refuses, quoting it
        WHEN Settings is constructed
        THEN the error names the setting and holds no part of the value
        """
        # GIVEN
        _configure_prod(monkeypatch, tmp_path)
        if variable.startswith("ASSISTANT"):
            monkeypatch.setenv("ASSISTANT_ANSWER_PROVIDER", "api")
            monkeypatch.setenv("ASSISTANT_API_KEY_OVH", _FAKE_KEY)
        monkeypatch.setenv(variable, value)

        # WHEN
        with pytest.raises(ValidationError) as caught:
            Settings()

        # THEN
        assert f"{variable.lower()} must be a valid URL" in str(caught.value)
        assert "value-sentinel" not in str(caught.value)

    def test_rejects_unconfigured_email_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN the production profile with the HTTP email provider but no API key
        WHEN Settings is constructed
        THEN validation fails, so the console sender cannot silently take over and
            write reset links to the log instead of delivering them
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "prod")
        monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
        monkeypatch.setenv("CLOUDFLARE_ORIGIN_SECRET", "an-origin-verify-secret")
        monkeypatch.setenv("CORS_ORIGINS", '["https://app.example.com"]')
        monkeypatch.setenv("FRONTEND_BASE_URL", "https://app.example.com")
        monkeypatch.setenv("EMAIL_PROVIDER", "http")
        monkeypatch.delenv("EMAIL_API_KEY", raising=False)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="email_api_key is required"):
            Settings()

    def test_rejects_console_email_provider_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN the production profile left on the console email provider
        WHEN Settings is constructed
        THEN validation fails
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "prod")
        monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
        monkeypatch.setenv("CLOUDFLARE_ORIGIN_SECRET", "an-origin-verify-secret")
        monkeypatch.setenv("CORS_ORIGINS", '["https://app.example.com"]')
        monkeypatch.setenv("FRONTEND_BASE_URL", "https://app.example.com")
        monkeypatch.setenv("EMAIL_PROVIDER", "console")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="email_api_key is required"):
            Settings()

    def test_rejects_debug_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN a fully configured production profile with DEBUG on
        WHEN Settings is constructed
        THEN validation fails
        """
        # GIVEN
        _configure_prod(monkeypatch, tmp_path)
        monkeypatch.setenv("DEBUG", "true")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="debug must be off"):
            Settings()

    def test_rejects_missing_migration_url_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN a production profile with no MIGRATION_DATABASE_URL
        WHEN Settings is constructed
        THEN validation fails, so migrations cannot silently run as the app role
        """
        # GIVEN
        _configure_prod(monkeypatch, tmp_path)
        monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="migration_database_url is required"):
            Settings()

    def test_accepts_production_with_the_bot_check_switched_off(self, monkeypatch, tmp_path):
        """
        GIVEN a fully configured production profile with the bot check switched off
        WHEN Settings is constructed
        THEN it validates, so the switch stays usable on a running deploy

        The check is fail-closed, so a Cloudflare siteverify outage answers 403 to
        every real user on all four endpoints. If a deploy refused to boot with the
        check off, the only way out of that outage would be reverting and
        redeploying. The state is not silent: ``api/main.py`` records it at ERROR
        when the service starts.
        """
        # GIVEN
        _configure_prod(monkeypatch, tmp_path)
        monkeypatch.setenv("TURNSTILE_ENABLED", "false")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.turnstile_enabled is False

    def test_ignores_the_turnstile_secret_when_the_check_is_off(self, monkeypatch, tmp_path):
        """
        GIVEN production with the check off and neither a secret nor a hostname list
        WHEN Settings is constructed
        THEN it validates, since neither value is read while the check is off

        The invariant is a consistency check on the configuration, not a demand that
        the check be on: an operator turning it off has no reason to keep a secret
        and a hostname list in place, and requiring them would make the switch
        awkward to flip in exactly the hurry it exists for.
        """
        # GIVEN
        _configure_prod(monkeypatch, tmp_path)
        monkeypatch.setenv("TURNSTILE_ENABLED", "false")
        monkeypatch.delenv("TURNSTILE_SECRET_KEY", raising=False)
        monkeypatch.setenv("TURNSTILE_HOSTNAMES", "[]")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.turnstile_secret_key == ""
        assert settings.turnstile_hostnames == []

    def test_rejects_missing_turnstile_secret_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN a production profile with the check on but no TURNSTILE_SECRET_KEY
        WHEN Settings is constructed
        THEN validation fails, since every siteverify call would be refused
        """
        # GIVEN
        _configure_prod(monkeypatch, tmp_path)
        monkeypatch.delenv("TURNSTILE_SECRET_KEY", raising=False)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="turnstile_secret_key"):
            Settings()

    def test_rejects_empty_turnstile_hostnames_in_production(self, monkeypatch, tmp_path):
        """
        GIVEN a production profile with the check on but no allowed hostnames
        WHEN Settings is constructed
        THEN validation fails, since a token can match nothing in an empty list
        """
        # GIVEN
        _configure_prod(monkeypatch, tmp_path)
        monkeypatch.setenv("TURNSTILE_HOSTNAMES", "[]")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="turnstile_hostnames"):
            Settings()


class TestDeployedDevInvariants:
    """The dev profile is held to the deploy invariants when it runs on Railway.

    A dev *service* has its own database and a public URL, so "dev" there means the
    data is separate, not that the service may be weakly configured. A laptop and a
    CI runner carry no RAILWAY_* marker and stay unconstrained.
    """

    def _configure_railway_dev(self, monkeypatch, tmp_path):
        """Set a fully valid *deployed* dev environment; each test weakens one part."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("TESTING", raising=False)
        monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "dev")
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")
        monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://migrator:pass@host:5432/db")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
        monkeypatch.setenv("CORS_ORIGINS", '["https://dev.your-domain.example"]')
        monkeypatch.setenv("FRONTEND_BASE_URL", "https://dev.your-domain.example")
        monkeypatch.setenv("EMAIL_PROVIDER", "http")
        monkeypatch.setenv("EMAIL_API_KEY", "a-resend-api-key")
        monkeypatch.setenv("CLOUDFLARE_ORIGIN_SECRET", "a-dev-origin-lock-value")
        monkeypatch.setenv("TURNSTILE_ENABLED", "true")
        monkeypatch.setenv("TURNSTILE_SECRET_KEY", "a-dev-turnstile-secret")
        monkeypatch.setenv("TURNSTILE_HOSTNAMES", '["dev.your-domain.example"]')

    def test_local_dev_stays_unconstrained(self, monkeypatch, tmp_path):
        """
        GIVEN the dev profile with development defaults and no Railway marker
        WHEN Settings is constructed
        THEN validation passes
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "weak")
        monkeypatch.setenv("DATABASE_URL", "sqlite:///./become.db")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.environment is Environment.DEV

    def test_railway_dev_rejects_weak_secret(self, monkeypatch, tmp_path):
        """
        GIVEN the dev profile on a Railway service with a weak secret
        WHEN Settings is constructed
        THEN validation fails
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("TESTING", raising=False)
        monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "dev")
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "weak")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="secret_key"):
            Settings()

    def test_railway_dev_accepts_a_full_configuration(self, monkeypatch, tmp_path):
        """
        GIVEN the dev profile on Railway configured like a real deploy
        WHEN Settings is constructed
        THEN validation passes
        """
        # GIVEN
        self._configure_railway_dev(monkeypatch, tmp_path)

        # WHEN
        settings = Settings()

        # THEN
        assert settings.environment is Environment.DEV

    def test_railway_dev_rejects_missing_cloudflare_secret(self, monkeypatch, tmp_path):
        """
        GIVEN the dev profile on Railway with no CLOUDFLARE_ORIGIN_SECRET
        WHEN Settings is constructed
        THEN validation fails, because the dev service is fronted by Cloudflare too
        """
        # GIVEN
        self._configure_railway_dev(monkeypatch, tmp_path)
        monkeypatch.delenv("CLOUDFLARE_ORIGIN_SECRET", raising=False)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="cloudflare_origin_secret"):
            Settings()

    def test_pytest_profile_is_exempt_on_railway(self, monkeypatch, tmp_path):
        """
        GIVEN TESTING=1 alongside a Railway marker on the dev profile
        WHEN Settings is constructed
        THEN validation passes, so a CI job on Railway is not held to deploy rules
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "dev")
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "weak")
        monkeypatch.setenv("DATABASE_URL", "sqlite:///./become.db")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.environment is Environment.DEV


class TestStagingInvariants:
    """The staging (TEST) profile enforces the same core invariants as prod."""

    def _configure_staging(self, monkeypatch, tmp_path):
        """Set a fully valid *deployed* staging environment; each test weakens one part.

        The conftest sets TESTING=1 for the whole suite, but the real staging deploy
        does not, so it is cleared here for the TEST-profile invariants to fire.
        """
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("TESTING", raising=False)
        monkeypatch.setenv("APP_ENV", "test")
        monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
        monkeypatch.setenv("CORS_ORIGINS", '["https://staging.example.com"]')
        monkeypatch.setenv("FRONTEND_BASE_URL", "https://staging.example.com")
        monkeypatch.setenv("EMAIL_PROVIDER", "http")
        monkeypatch.setenv("EMAIL_API_KEY", "a-resend-api-key")
        monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://migrator:pass@host:5432/db")
        monkeypatch.setenv("CLOUDFLARE_ORIGIN_SECRET", "a-staging-origin-lock-value")
        monkeypatch.setenv("TURNSTILE_ENABLED", "true")
        monkeypatch.setenv("TURNSTILE_SECRET_KEY", "a-staging-turnstile-secret")
        monkeypatch.setenv("TURNSTILE_HOSTNAMES", '["staging.example.com"]')

    def test_accepts_fully_configured_staging(self, monkeypatch, tmp_path):
        """
        GIVEN a fully configured staging profile
        WHEN Settings is constructed
        THEN validation passes
        """
        # GIVEN
        self._configure_staging(monkeypatch, tmp_path)

        # WHEN
        settings = Settings()

        # THEN
        assert settings.environment is Environment.TEST

    def test_rejects_missing_cloudflare_secret_in_staging(self, monkeypatch, tmp_path):
        """
        GIVEN the staging profile with no CLOUDFLARE_ORIGIN_SECRET
        WHEN Settings is constructed
        THEN validation fails, because staging is fronted by Cloudflare too
        """
        # GIVEN
        self._configure_staging(monkeypatch, tmp_path)
        monkeypatch.delenv("CLOUDFLARE_ORIGIN_SECRET", raising=False)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="cloudflare_origin_secret"):
            Settings()

    def test_rejects_insecure_secret_in_staging(self, monkeypatch, tmp_path):
        """
        GIVEN the staging profile with a default secret key
        WHEN Settings is constructed
        THEN validation fails
        """
        # GIVEN
        self._configure_staging(monkeypatch, tmp_path)
        monkeypatch.setenv("SECRET_KEY", "changeme")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="secret_key"):
            Settings()

    def test_rejects_missing_redis_url_in_staging(self, monkeypatch, tmp_path):
        """
        GIVEN the staging profile with no REDIS_URL
        WHEN Settings is constructed
        THEN validation fails
        """
        # GIVEN
        self._configure_staging(monkeypatch, tmp_path)
        monkeypatch.delenv("REDIS_URL", raising=False)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="redis_url is required"):
            Settings()

    def test_rejects_localhost_cors_in_staging(self, monkeypatch, tmp_path):
        """
        GIVEN the staging profile with only localhost CORS origins
        WHEN Settings is constructed
        THEN validation fails
        """
        # GIVEN
        self._configure_staging(monkeypatch, tmp_path)
        monkeypatch.setenv("CORS_ORIGINS", '["http://localhost:3000"]')

        # WHEN/THEN
        with pytest.raises(ValidationError, match="cors_origins"):
            Settings()

    def test_rejects_sqlite_in_staging(self, monkeypatch, tmp_path):
        """
        GIVEN the staging profile with a SQLite database URL
        WHEN Settings is constructed
        THEN validation fails
        """
        # GIVEN
        self._configure_staging(monkeypatch, tmp_path)
        monkeypatch.setenv("DATABASE_URL", "sqlite:///./staging.db")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="SQLite"):
            Settings()

    def test_rejects_unconfigured_email_in_staging(self, monkeypatch, tmp_path):
        """
        GIVEN the deployed staging profile with no email API key
        WHEN Settings is constructed
        THEN validation fails
        """
        # GIVEN
        self._configure_staging(monkeypatch, tmp_path)
        monkeypatch.delenv("EMAIL_API_KEY", raising=False)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="email_api_key is required"):
            Settings()

    def test_accepts_staging_with_the_bot_check_switched_off(self, monkeypatch, tmp_path):
        """
        GIVEN the deployed staging profile with the bot check switched off
        WHEN Settings is constructed
        THEN it validates, so staging keeps the same kill switch production has
        """
        # GIVEN
        self._configure_staging(monkeypatch, tmp_path)
        monkeypatch.setenv("TURNSTILE_ENABLED", "false")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.turnstile_enabled is False

    def test_rejects_staging_with_the_check_on_and_no_secret(self, monkeypatch, tmp_path):
        """
        GIVEN the deployed staging profile with the check on but no secret
        WHEN Settings is constructed
        THEN validation fails, since every siteverify call would be refused
        """
        # GIVEN
        self._configure_staging(monkeypatch, tmp_path)
        monkeypatch.delenv("TURNSTILE_SECRET_KEY", raising=False)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="turnstile_secret_key"):
            Settings()


class TestLoggingSettings:
    """Tests for logging-related settings."""

    @pytest.fixture(autouse=True)
    def _isolate_logging_env(self, monkeypatch, tmp_path):
        """Isolate from the local .env file and any sink variables of the process.

        The test environment blanks the Sentry and Better Stack variables to keep a
        developer's .env out of the suite, and a blank value is not the default the
        tests below look for.
        """
        monkeypatch.chdir(tmp_path)
        for var in ("SENTRY_DSN", "BETTERSTACK_SOURCE_TOKEN", "BETTERSTACK_INGESTING_HOST"):
            monkeypatch.delenv(var, raising=False)

    def test_log_level_defaults_to_info(self, monkeypatch):
        """
        GIVEN Settings without an explicit log level
        WHEN constructed
        THEN log_level defaults to INFO
        """
        # GIVEN
        monkeypatch.delenv("LOG_LEVEL")

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.log_level == "INFO"

    def test_log_file_defaults_to_none(self):
        """
        GIVEN Settings without an explicit log file
        WHEN constructed
        THEN log_file defaults to None
        """
        # GIVEN/WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.log_file is None

    def test_reads_log_level_from_env(self, monkeypatch, tmp_path):
        """
        GIVEN LOG_LEVEL is set in the environment
        WHEN Settings is constructed
        THEN log_level reflects the env value
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("LOG_LEVEL", "DEBUG")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.log_level == "DEBUG"

    def test_normalizes_lowercase_log_level(self, monkeypatch, tmp_path):
        """
        GIVEN LOG_LEVEL set in lowercase
        WHEN Settings is constructed
        THEN log_level is upper-cased to a valid level
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("LOG_LEVEL", "debug")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.log_level == "DEBUG"

    def test_rejects_invalid_log_level(self):
        """
        GIVEN an unsupported log level
        WHEN Settings is constructed
        THEN a validation error is raised at load time
        """
        # GIVEN/WHEN / THEN
        with pytest.raises(ValidationError):
            Settings(secret_key="test-secret-key", log_level="VERBOSE")

    def test_sentry_dsn_defaults_to_none(self):
        """
        GIVEN Settings without an explicit Sentry DSN
        WHEN constructed
        THEN sentry_dsn defaults to None
        """
        # GIVEN/WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.sentry_dsn is None

    def test_betterstack_fields_default_to_none(self):
        """
        GIVEN Settings without Better Stack variables
        WHEN constructed
        THEN both Better Stack fields default to None
        """
        # GIVEN/WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.betterstack_source_token is None
        assert settings.betterstack_ingesting_host is None


class TestProfileLogLevelDefault:
    """Tests for the per-profile LOG_LEVEL fallback."""

    @pytest.mark.parametrize(
        ("app_env", "expected"),
        [("dev", "DEBUG"), ("test", "INFO"), ("prod", "INFO")],
    )
    def test_unset_log_level_follows_the_profile(self, monkeypatch, tmp_path, app_env, expected):
        """
        GIVEN LOG_LEVEL is not set anywhere
        WHEN Settings is constructed under a given profile
        THEN log_level is that profile's default, not the bare field default
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("LOG_LEVEL", raising=False)
        monkeypatch.setenv("APP_ENV", app_env)
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value-for-tests")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/db")
        monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgresql://mig:pass@host:5432/db")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
        monkeypatch.setenv("CLOUDFLARE_ORIGIN_SECRET", "an-origin-verify-secret-for-tests")
        monkeypatch.setenv("CORS_ORIGINS", '["https://app.example.com"]')
        monkeypatch.setenv("FRONTEND_BASE_URL", "https://app.example.com")
        monkeypatch.setenv("EMAIL_PROVIDER", "http")
        monkeypatch.setenv("EMAIL_API_KEY", "a-resend-api-key-for-tests")
        monkeypatch.setenv("TURNSTILE_ENABLED", "true")
        monkeypatch.setenv("TURNSTILE_SECRET_KEY", "a-turnstile-secret-for-tests")
        monkeypatch.setenv("TURNSTILE_HOSTNAMES", '["app.example.com"]')

        # WHEN
        settings = Settings()

        # THEN
        assert settings.log_level == expected

    def test_explicit_log_level_beats_the_profile_default(self, monkeypatch, tmp_path):
        """
        GIVEN LOG_LEVEL is set explicitly on a profile whose default differs
        WHEN Settings is constructed
        THEN the explicit value wins
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("LOG_LEVEL", "WARNING")

        # WHEN
        settings = Settings()

        # THEN: the dev default is DEBUG, so this proves the override, not the default
        assert settings.log_level == "WARNING"

    def test_explicit_kwarg_beats_the_profile_default(self, monkeypatch, tmp_path):
        """
        GIVEN log_level passed directly as a keyword argument
        WHEN Settings is constructed under the dev profile
        THEN the keyword wins over the profile default
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("LOG_LEVEL", raising=False)
        monkeypatch.setenv("APP_ENV", "dev")

        # WHEN
        settings = Settings(secret_key="irrelevant-for-dev", log_level="ERROR")

        # THEN
        assert settings.log_level == "ERROR"


_PROVIDER_ROLES = [
    ("assistant_answer_provider", "assistant_answer_llm_base_url"),
    ("assistant_llm_provider", "assistant_llm_base_url"),
    ("assistant_embedding_provider", "assistant_embedding_base_url"),
]
# The same roles with their model setting and a reviewed model id, for the pin tests.
_PINNED_ROLES = [
    ("assistant_answer_llm_base_url", "assistant_answer_llm_model", "Qwen3.5-9B"),
    ("assistant_llm_base_url", "assistant_llm_model", "Qwen3.5-9B"),
    ("assistant_embedding_base_url", "assistant_embedding_model", "bge-m3"),
]
_REMOTE_URL = "https://models.example.test/v1"
_PROVIDER_HOST = "oai.endpoints.kepler.ai.cloud.ovh.net"
_PROVIDER_URL = f"https://{_PROVIDER_HOST}/v1"
_LANGSMITH_LIBRARY_SWITCHES = [
    "LANGSMITH_TRACING_V2",
    "LANGCHAIN_TRACING_V2",
    "LANGSMITH_TRACING",
    "LANGCHAIN_TRACING",
]
_LANGSMITH_RUNS_ENDPOINTS = ["LANGSMITH_RUNS_ENDPOINTS", "LANGCHAIN_RUNS_ENDPOINTS"]
_FAKE_KEY = "ovh-test-key"  # pragma: allowlist secret
_DEPLOYED_DATABASE_URL = "postgresql://user:pass@host:5432/db"
_DEPLOYED_MIGRATION_URL = "postgresql://migrator:pass@host:5432/db"
_VECTOR_PASSWORD = "vec-reader-pw"  # pragma: allowlist secret
_VECTOR_URL = (
    f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}@corpus-db.railway.internal:5432"
    "/corpus?sslmode=require"
)


class TestAssistantSettings:
    """The assistant runs on a laptop and on dev and prod with hosted roles."""

    def test_assistant_is_off_by_default(self, monkeypatch, tmp_path):
        """
        GIVEN Settings without an explicit override and no .env file in reach
        WHEN constructed
        THEN assistant_enabled defaults to False
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("ASSISTANT_ENABLED", raising=False)

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.assistant_enabled is False

    def test_assistant_sources_are_hidden_by_default(self, monkeypatch, tmp_path):
        """
        GIVEN Settings without an explicit override and no .env file in reach
        WHEN constructed
        THEN assistant_show_sources defaults to False
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("ASSISTANT_SHOW_SOURCES", raising=False)

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.assistant_show_sources is False

    def test_assistant_sources_are_shown_when_the_variable_says_true(self, monkeypatch, tmp_path):
        """
        GIVEN ASSISTANT_SHOW_SOURCES=true in the environment
        WHEN Settings is constructed
        THEN assistant_show_sources is True
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("ASSISTANT_SHOW_SOURCES", "true")

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.assistant_show_sources is True

    def test_local_dev_allows_the_assistant_switched_on(self, monkeypatch, tmp_path):
        """
        GIVEN the dev profile with no Railway marker (a laptop)
        WHEN Settings is constructed with assistant_enabled=true
        THEN validation passes
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("ASSISTANT_ENABLED", "true")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_enabled is True

    @staticmethod
    def _configure_deployed_assistant(
        monkeypatch, tmp_path, *, profile: str, railway_name: str | None, testing: bool = False
    ) -> None:
        """Set a fully valid deployed service with the assistant on and every role hosted.

        Every deploy invariant is set explicitly, because Settings loads the real .env
        locally and CI runs clean. Each test then changes the one part it is about.
        """
        monkeypatch.chdir(tmp_path)
        if testing:
            monkeypatch.setenv("TESTING", "1")
        else:
            monkeypatch.delenv("TESTING", raising=False)
        if railway_name is None:
            monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        else:
            monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", railway_name)
        monkeypatch.setenv("APP_ENV", profile)
        monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
        monkeypatch.setenv("DATABASE_URL", _DEPLOYED_DATABASE_URL)
        monkeypatch.setenv("MIGRATION_DATABASE_URL", _DEPLOYED_MIGRATION_URL)
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
        monkeypatch.setenv("CLOUDFLARE_ORIGIN_SECRET", "an-origin-verify-secret")
        monkeypatch.setenv("CORS_ORIGINS", '["https://app.example.com"]')
        monkeypatch.setenv("FRONTEND_BASE_URL", "https://app.example.com")
        monkeypatch.setenv("EMAIL_PROVIDER", "http")
        monkeypatch.setenv("EMAIL_API_KEY", "a-resend-api-key")
        monkeypatch.setenv("DEBUG", "false")
        monkeypatch.setenv("TURNSTILE_ENABLED", "true")
        monkeypatch.setenv("TURNSTILE_SECRET_KEY", "a-turnstile-secret")
        monkeypatch.setenv("TURNSTILE_HOSTNAMES", '["app.example.com"]')
        monkeypatch.setenv("ASSISTANT_ENABLED", "true")
        monkeypatch.delenv("ASSISTANT_MODE", raising=False)
        monkeypatch.setenv("ASSISTANT_API_KEY_OVH", _FAKE_KEY)
        monkeypatch.setenv("ASSISTANT_VECTOR_DB_URL", _VECTOR_URL)
        monkeypatch.setenv("ASSISTANT_RATE_LIMIT_PER_HOUR", "60")
        monkeypatch.setenv("ASSISTANT_ADDRESS_TURNS_PER_HOUR", "240")
        monkeypatch.setenv("ASSISTANT_GLOBAL_TURNS_PER_HOUR", "600")
        for name in [*_LANGSMITH_LIBRARY_SWITCHES, *_LANGSMITH_RUNS_ENDPOINTS]:
            monkeypatch.delenv(name, raising=False)
        for provider, url in _PROVIDER_ROLES:
            monkeypatch.setenv(provider.upper(), "api")
            monkeypatch.setenv(url.upper(), _PROVIDER_URL)
        for _, model, model_id in _PINNED_ROLES:
            monkeypatch.setenv(model.upper(), model_id)

    @pytest.mark.parametrize(
        ("profile", "railway_name"),
        [
            ("dev", "dev"),
            ("prod", "prod"),
            ("prod", None),
            ("prod", "dev"),
            ("dev", "prod"),
            ("test", "prod"),
            ("dev", " Dev "),
            ("dev", "PROD"),
            ("dev", " prod "),
        ],
    )
    def test_allows_the_assistant_on_the_dev_and_prod_services(
        self, monkeypatch, tmp_path, profile, railway_name
    ):
        """
        GIVEN a fully configured deployed service, the prod profile and the Railway prod
            environment included, with every model role hosted
        WHEN Settings is constructed with assistant_enabled=true
        THEN validation passes, the Railway name compared stripped and case-insensitively
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile=profile, railway_name=railway_name
        )

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_enabled is True
        assert settings.is_deploy

    @pytest.mark.parametrize(
        ("profile", "railway_name"),
        [
            ("dev", "production"),
            ("dev", "PRODUCTION"),
            ("dev", "staging"),
            ("dev", "pr-123"),
            ("dev", "prod-eu"),
            ("dev", ""),
            ("dev", "test"),
            ("dev", " Test "),
            ("prod", "production"),
            ("prod", "staging"),
            ("prod", "test"),
            ("test", "test"),
            ("test", "TEST"),
            ("test", "pr-123"),
        ],
    )
    def test_rejects_the_assistant_on_an_unknown_railway_environment(
        self, monkeypatch, tmp_path, profile, railway_name
    ):
        """
        GIVEN a fully configured service whose Railway environment is none of dev and prod
            (a retired or preview name, including test, or an empty one), under any profile
        WHEN Settings is constructed with assistant_enabled=true
        THEN validation fails, naming the field and the allowed environments
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile=profile, railway_name=railway_name
        )

        # WHEN/THEN
        with pytest.raises(
            ValidationError, match=r"assistant_enabled must stay false.*dev and prod"
        ):
            Settings()

    @pytest.mark.parametrize(
        ("profile", "railway_name"), [("prod", None), ("prod", "prod"), ("dev", "prod")]
    )
    @pytest.mark.parametrize(
        ("overrides", "message"),
        [
            ({"ASSISTANT_ANSWER_PROVIDER": "local"}, "assistant_answer_provider must be api"),
            ({"ASSISTANT_LLM_PROVIDER": "local"}, "assistant_llm_provider must be api"),
            ({"ASSISTANT_EMBEDDING_PROVIDER": "local"}, "assistant_embedding_provider must be api"),
            ({"ASSISTANT_VECTOR_DB_URL": ""}, "assistant_vector_db_url must be set"),
            ({"ASSISTANT_RATE_LIMIT_PER_HOUR": "0"}, "assistant_rate_limit_per_hour must be above"),
            (
                {"ASSISTANT_ADDRESS_TURNS_PER_HOUR": "0"},
                "assistant_address_turns_per_hour must be above",
            ),
            (
                {"ASSISTANT_GLOBAL_TURNS_PER_HOUR": "0"},
                "assistant_global_turns_per_hour must be above",
            ),
            (
                {"ASSISTANT_ADDRESS_TURNS_PER_HOUR": "600"},
                "assistant_address_turns_per_hour must be below",
            ),
            (
                {"ASSISTANT_ADDRESS_TURNS_PER_HOUR": "700"},
                "assistant_address_turns_per_hour must be below",
            ),
            (
                {
                    "ASSISTANT_LANGSMITH_ENABLED": "true",
                    "ASSISTANT_LANGSMITH_API_KEY": "lsv2_test",  # pragma: allowlist secret
                    "ASSISTANT_LANGSMITH_ENDPOINT": "https://api.smith.langchain.com",
                    "ASSISTANT_LANGSMITH_PROJECT": "become-assistant-prod",
                },
                "assistant_langsmith_endpoint must be the EU",
            ),
        ],
    )
    def test_holds_the_prod_service_to_the_deploy_rules(
        self, monkeypatch, tmp_path, profile, railway_name, overrides, message
    ):
        """
        GIVEN a fully configured prod service (by profile, by Railway environment, or both)
            with the assistant on and one deploy rule broken: a local model role, an empty
            corpus database URL, a zero message limit or a non-EU LangSmith endpoint
        WHEN Settings is constructed
        THEN validation fails with that rule's message, as it does on dev
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile=profile, railway_name=railway_name
        )
        for name, value in overrides.items():
            monkeypatch.setenv(name, value)

        # WHEN/THEN
        with pytest.raises(ValidationError, match=message):
            Settings()

    @pytest.mark.parametrize(("provider", "url"), _PROVIDER_ROLES)
    @pytest.mark.parametrize(("profile", "railway_name"), [("dev", "dev"), ("test", "prod")])
    def test_rejects_a_local_role_on_a_deployed_service(
        self, monkeypatch, tmp_path, profile, railway_name, provider, url
    ):
        """
        GIVEN a deployed service (the dev profile on Railway dev, or the test profile on
        Railway prod) with one model role left local
        WHEN Settings is constructed with assistant_enabled=true
        THEN validation fails, naming that role's provider setting
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile=profile, railway_name=railway_name
        )
        monkeypatch.setenv(provider.upper(), "local")
        monkeypatch.setenv(url.upper(), "http://127.0.0.1:8081/v1")

        # WHEN/THEN
        with pytest.raises(ValidationError, match=f"{provider}.*api") as excinfo:
            Settings()
        assert _FAKE_KEY not in str(excinfo.value)

    def test_names_every_local_role_in_one_message(self, monkeypatch, tmp_path):
        """
        GIVEN a deployed dev service with all three roles left local
        WHEN Settings is constructed with assistant_enabled=true
        THEN the message lists all three provider settings
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        for provider, _ in _PROVIDER_ROLES:
            monkeypatch.setenv(provider.upper(), "local")

        # WHEN/THEN
        with pytest.raises(ValidationError) as excinfo:
            Settings()
        for provider, _ in _PROVIDER_ROLES:
            assert provider in str(excinfo.value)

    @pytest.mark.parametrize("railway_name", ["production", "prod-eu"])
    def test_checks_the_railway_environment_even_with_testing_set(
        self, monkeypatch, tmp_path, railway_name
    ):
        """
        GIVEN TESTING=1 alongside an unknown Railway environment, so is_deploy is false, with
            every role hosted
        WHEN Settings is constructed with assistant_enabled=true
        THEN the environment rule still refuses it, since a process on Railway is a
            deployed service whatever else is set alongside it
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile="dev", railway_name=railway_name, testing=True
        )

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_enabled must stay false"):
            Settings()

    def test_holds_railway_prod_to_the_deploy_rules_even_with_testing_set(
        self, monkeypatch, tmp_path
    ):
        """
        GIVEN TESTING=1 alongside Railway environment prod, so is_deploy is false, with
            one model role left local
        WHEN Settings is constructed with assistant_enabled=true
        THEN the hosted-roles rule still refuses it, since a process on Railway prod is a
            deployed service whatever else is set alongside it
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile="dev", railway_name="prod", testing=True
        )
        monkeypatch.setenv("ASSISTANT_ANSWER_PROVIDER", "local")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_answer_provider must be api"):
            Settings()

    def test_checks_the_hosted_roles_even_with_testing_set(self, monkeypatch, tmp_path):
        """
        GIVEN TESTING=1 alongside Railway environment dev, so is_deploy is false, with
            one role left local
        WHEN Settings is constructed with assistant_enabled=true
        THEN the hosted-roles rule still refuses it, naming that role
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile="dev", railway_name="dev", testing=True
        )
        monkeypatch.setenv("ASSISTANT_ANSWER_PROVIDER", "local")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_answer_provider must be api"):
            Settings()

    @pytest.mark.parametrize(
        ("profile", "railway_name"), [("dev", "dev"), ("prod", "prod"), ("prod", None)]
    )
    @pytest.mark.parametrize("url", [role[0] for role in _PINNED_ROLES])
    @pytest.mark.parametrize(
        "bad_url",
        [
            "https://api.openai.com/v1",
            "https://oai.endpoints.kepler.ai.cloud.ovh.net.evil.test/v1",
            "https://oai.endpoints.kepler.ai.cloud.ovh.net./v1",
            "https://evil-oai.endpoints.kepler.ai.cloud.ovh.net/v1",
            "https://user:pw@oai.endpoints.kepler.ai.cloud.ovh.net/v1",  # pragma: allowlist secret
            "https://alice@oai.endpoints.kepler.ai.cloud.ovh.net/v1",
            "https://oai.endpoints.kepler.ai.cloud.ovh.net:8443/v1",
            "https://oai.endpoints.kepler.ai.cloud.ovh.net:abc/v1",
        ],
    )
    def test_rejects_an_unreviewed_provider_url_on_a_deployed_service(
        self, monkeypatch, tmp_path, profile, railway_name, url, bad_url
    ):
        """
        GIVEN a deployed service (dev, prod, or the prod profile without a Railway marker)
            with one role's base URL naming a host outside the
            reviewed list: another provider, a lookalike suffix, a trailing dot, a prefix
            lookalike, userinfo, a port other than 443 or a non-numeric port
        WHEN Settings is constructed with assistant_enabled=true
        THEN validation fails naming that URL setting, and the message carries neither
            the URL nor its host nor its credentials
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile=profile, railway_name=railway_name
        )
        monkeypatch.setenv(url.upper(), bad_url)

        # WHEN/THEN
        with pytest.raises(ValidationError, match=f"{url} must name a reviewed provider host") as e:
            Settings()
        message = str(e.value)
        for leaked in ("openai.com", "evil", "user:pw", "alice", "8443", "abc"):
            assert leaked not in message
        assert _PROVIDER_HOST not in message

    @pytest.mark.parametrize(
        ("profile", "railway_name"), [("dev", "dev"), ("prod", "prod"), ("prod", None)]
    )
    @pytest.mark.parametrize("model", [role[1] for role in _PINNED_ROLES])
    @pytest.mark.parametrize(
        "bad_model",
        ["gpt-5", "qwen3.5-9b", " Qwen3.5-9B", "bge-m3 ", "BGE-M3", ""],
    )
    def test_rejects_an_unreviewed_model_id_on_a_deployed_service(
        self, monkeypatch, tmp_path, profile, railway_name, model, bad_model
    ):
        """
        GIVEN a deployed service (dev, prod, or the prod profile without a Railway marker)
            with one role's model id outside its reviewed set: an
            unlisted model, a case variant, one with a surrounding space or an empty one
        WHEN Settings is constructed with assistant_enabled=true
        THEN validation fails naming that model setting, and the message carries no id
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile=profile, railway_name=railway_name
        )
        monkeypatch.setenv(model.upper(), bad_model)

        # WHEN/THEN
        with pytest.raises(ValidationError, match=f"{model} must be a reviewed model id") as e:
            Settings()
        if bad_model.strip():
            assert bad_model.strip() not in str(e.value)

    @pytest.mark.parametrize("model", [role[1] for role in _PINNED_ROLES])
    def test_rejects_a_local_default_model_id_on_a_deployed_service(
        self, monkeypatch, tmp_path, model
    ):
        """
        GIVEN a deployed prod service with one role's model env var removed, so the code
            default (a local id) applies
        WHEN Settings is constructed with assistant_enabled=true
        THEN validation fails naming that model setting
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile="prod", railway_name="prod"
        )
        monkeypatch.delenv(model.upper(), raising=False)

        # WHEN/THEN
        with pytest.raises(ValidationError, match=f"{model} must be a reviewed model id"):
            Settings()

    @pytest.mark.parametrize(
        ("model", "swapped_id"),
        [
            ("assistant_embedding_model", "Qwen3.5-9B"),
            ("assistant_answer_llm_model", "bge-m3"),
            ("assistant_llm_model", "bge-m3"),
        ],
    )
    def test_keeps_chat_and_embedding_model_ids_apart_on_a_deployed_service(
        self, monkeypatch, tmp_path, model, swapped_id
    ):
        """
        GIVEN a deployed dev service with the chat model id on the embedding role, or the
            embedding model id on a chat role
        WHEN Settings is constructed with assistant_enabled=true
        THEN validation fails naming that model setting
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv(model.upper(), swapped_id)

        # WHEN/THEN
        with pytest.raises(ValidationError, match=f"{model} must be a reviewed model id") as e:
            Settings()
        assert swapped_id not in str(e.value)

    @pytest.mark.parametrize(("url", "model", "model_id"), _PINNED_ROLES)
    @pytest.mark.parametrize(
        "good_url",
        [
            "https://OAI.Endpoints.Kepler.AI.Cloud.OVH.net/v1",
            "https://oai.endpoints.kepler.ai.cloud.ovh.net:443/v1",
        ],
    )
    def test_accepts_an_upper_case_host_and_an_explicit_443_port(
        self, monkeypatch, tmp_path, url, model, model_id, good_url
    ):
        """
        GIVEN a deployed dev service whose base URL spells the reviewed host in upper case
            or names port 443 explicitly
        WHEN Settings is constructed with assistant_enabled=true
        THEN validation passes, since the host is compared lower-cased and 443 is the default
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv(url.upper(), good_url)

        # WHEN
        settings = Settings()

        # THEN
        assert getattr(settings, url) == good_url
        assert getattr(settings, model) == model_id

    @pytest.mark.parametrize("mode", ["agent", "hybrid"])
    @pytest.mark.parametrize(
        ("profile", "railway_name", "testing"),
        [
            ("dev", "dev", False),
            ("prod", "prod", False),
            ("prod", None, False),
            ("dev", "prod", True),
        ],
    )
    def test_rejects_a_tool_mode_on_a_deployed_service(
        self, monkeypatch, tmp_path, profile, railway_name, testing, mode
    ):
        """
        GIVEN a fully configured deployed service, the Railway dev, the Railway prod, the
            prod profile without Railway and Railway prod with TESTING set included, and
            ASSISTANT_MODE set to a mode that gives the model tools
        WHEN Settings is constructed with assistant_enabled=true
        THEN validation fails on the mode, since only workflow has its controls
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile=profile, railway_name=railway_name, testing=testing
        )
        monkeypatch.setenv("ASSISTANT_MODE", mode)

        # WHEN/THEN
        with pytest.raises(
            ValidationError, match="assistant_mode must be workflow on a deployed service"
        ):
            Settings()

    @pytest.mark.parametrize("mode", ["workflow", None])
    @pytest.mark.parametrize(
        ("profile", "railway_name", "testing"),
        [
            ("dev", "dev", False),
            ("prod", "prod", False),
            ("prod", None, False),
            ("dev", "prod", True),
        ],
    )
    def test_allows_workflow_mode_on_a_deployed_service(
        self, monkeypatch, tmp_path, profile, railway_name, testing, mode
    ):
        """
        GIVEN a fully configured deployed service with ASSISTANT_MODE set to workflow or
            left unset
        WHEN Settings is constructed with assistant_enabled=true
        THEN validation passes and the mode is workflow
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile=profile, railway_name=railway_name, testing=testing
        )
        if mode is not None:
            monkeypatch.setenv("ASSISTANT_MODE", mode)

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_mode == "workflow"

    def test_a_mode_added_to_the_reviewed_set_is_allowed_and_the_message_follows_it(
        self, monkeypatch, tmp_path
    ):
        """
        GIVEN _ASSISTANT_DEPLOY_MODES widened to workflow and hybrid, as a reviewed PR would
            do, and a deployed prod service
        WHEN Settings is constructed with hybrid and then with agent
        THEN hybrid passes and agent is refused with a message that names both allowed modes
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile="prod", railway_name="prod"
        )
        monkeypatch.setattr(
            config_module, "_ASSISTANT_DEPLOY_MODES", frozenset({"workflow", "hybrid"})
        )

        # WHEN
        monkeypatch.setenv("ASSISTANT_MODE", "hybrid")
        settings = Settings()
        monkeypatch.setenv("ASSISTANT_MODE", "agent")

        # THEN
        assert settings.assistant_mode == "hybrid"
        with pytest.raises(ValidationError, match="assistant_mode must be hybrid or workflow"):
            Settings()

    @pytest.mark.parametrize("mode", ["agent", "hybrid"])
    def test_a_laptop_may_use_any_assistant_mode(self, monkeypatch, tmp_path, mode):
        """
        GIVEN the dev profile with no Railway marker (a laptop), the assistant on, every
            role local and a mode that gives the model tools
        WHEN Settings is constructed
        THEN validation passes, since the mode rule binds deployed services only
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        monkeypatch.delenv("TESTING", raising=False)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("ASSISTANT_ENABLED", "true")
        monkeypatch.setenv("ASSISTANT_MODE", mode)
        for provider, _ in _PROVIDER_ROLES:
            monkeypatch.delenv(provider.upper(), raising=False)

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_mode == mode

    @pytest.mark.parametrize("mode", ["agent", "hybrid"])
    def test_the_ci_test_profile_may_use_any_assistant_mode(self, monkeypatch, tmp_path, mode):
        """
        GIVEN APP_ENV=test with TESTING=1 and no Railway marker (the CI test runner), the
            assistant on, every role local and a mode that gives the model tools
        WHEN Settings is constructed
        THEN validation passes, since the runner is not a deployed service
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        monkeypatch.setenv("APP_ENV", "test")
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-test")
        monkeypatch.setenv("ASSISTANT_ENABLED", "true")
        monkeypatch.setenv("ASSISTANT_MODE", mode)
        for provider, _ in _PROVIDER_ROLES:
            monkeypatch.delenv(provider.upper(), raising=False)

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_mode == mode

    @pytest.mark.parametrize("mode", ["agent", "hybrid"])
    def test_a_tool_mode_is_allowed_while_the_assistant_is_off_on_a_deployed_service(
        self, monkeypatch, tmp_path, mode
    ):
        """
        GIVEN a fully configured prod service with ASSISTANT_ENABLED=false and a mode that
            gives the model tools
        WHEN Settings is constructed
        THEN validation passes, since the deploy rules apply only to a service that runs the
            assistant
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile="prod", railway_name="prod"
        )
        monkeypatch.setenv("ASSISTANT_ENABLED", "false")
        monkeypatch.setenv("ASSISTANT_MODE", mode)

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_enabled is False
        assert settings.assistant_mode == mode

    def test_a_laptop_may_use_any_provider_host_and_model_id(self, monkeypatch, tmp_path):
        """
        GIVEN the dev profile with no Railway marker (a laptop), the assistant on, every
            role api with a key, a host outside the reviewed list and model id gpt-5
        WHEN Settings is constructed
        THEN validation passes, since the pins bind deployed services only
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        monkeypatch.delenv("TESTING", raising=False)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("ASSISTANT_ENABLED", "true")
        monkeypatch.setenv("ASSISTANT_API_KEY_OVH", _FAKE_KEY)
        for provider, url in _PROVIDER_ROLES:
            monkeypatch.setenv(provider.upper(), "api")
            monkeypatch.setenv(url.upper(), "https://api.openai.com/v1")
        for _, model, _ in _PINNED_ROLES:
            monkeypatch.setenv(model.upper(), "gpt-5")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_enabled is True
        assert settings.assistant_answer_llm_base_url == "https://api.openai.com/v1"
        assert settings.assistant_answer_llm_model == "gpt-5"

    def test_holds_railway_prod_to_the_provider_pins_even_with_testing_set(
        self, monkeypatch, tmp_path
    ):
        """
        GIVEN TESTING=1 alongside Railway environment prod, so is_deploy is false, with one
            role's base URL on an unreviewed host
        WHEN Settings is constructed with assistant_enabled=true
        THEN the provider pin still refuses it, since a process on Railway prod is a
            deployed service whatever else is set alongside it
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile="dev", railway_name="prod", testing=True
        )
        monkeypatch.setenv("ASSISTANT_ANSWER_LLM_BASE_URL", "https://api.openai.com/v1")

        # WHEN/THEN
        with pytest.raises(
            ValidationError, match="assistant_answer_llm_base_url must name a reviewed provider"
        ):
            Settings()

    def test_holds_railway_prod_to_the_model_pins_even_with_testing_set(
        self, monkeypatch, tmp_path
    ):
        """
        GIVEN TESTING=1 alongside Railway environment prod, with the embedding model id
            set to one that is not reviewed
        WHEN Settings is constructed with assistant_enabled=true
        THEN the model pin still refuses it, naming that model setting
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile="dev", railway_name="prod", testing=True
        )
        monkeypatch.setenv("ASSISTANT_EMBEDDING_MODEL", "gpt-5")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_embedding_model must be a reviewed"):
            Settings()

    def test_does_not_pin_providers_while_the_assistant_is_off(self, monkeypatch, tmp_path):
        """
        GIVEN a deployed prod service with the assistant off, a base URL on an unreviewed
            host and an unreviewed model id
        WHEN Settings is constructed
        THEN validation passes, since nothing calls the providers
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile="prod", railway_name="prod"
        )
        monkeypatch.setenv("ASSISTANT_ENABLED", "false")
        monkeypatch.setenv("ASSISTANT_ANSWER_LLM_BASE_URL", "https://api.openai.com/v1")
        monkeypatch.setenv("ASSISTANT_ANSWER_LLM_MODEL", "gpt-5")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_enabled is False

    def test_does_not_pin_providers_in_the_ci_test_profile(self, monkeypatch, tmp_path):
        """
        GIVEN APP_ENV=test with TESTING=1 and no Railway marker, the assistant on, every
            role api with a key, a host outside the reviewed list and model id gpt-5
        WHEN Settings is constructed
        THEN validation passes, since the runner is not a deployed service
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        monkeypatch.setenv("APP_ENV", "test")
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-test")
        monkeypatch.setenv("ASSISTANT_ENABLED", "true")
        monkeypatch.setenv("ASSISTANT_API_KEY_OVH", _FAKE_KEY)
        for provider, url in _PROVIDER_ROLES:
            monkeypatch.setenv(provider.upper(), "api")
            monkeypatch.setenv(url.upper(), "https://api.openai.com/v1")
        for _, model, _ in _PINNED_ROLES:
            monkeypatch.setenv(model.upper(), "gpt-5")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_enabled is True
        assert settings.assistant_answer_llm_model == "gpt-5"

    def test_allows_local_roles_in_the_ci_test_profile(self, monkeypatch, tmp_path):
        """
        GIVEN APP_ENV=test with TESTING=1 and no Railway marker (the CI test runner),
            the assistant on and every role local
        WHEN Settings is constructed
        THEN validation passes, since the runner is not a deployed service
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        monkeypatch.setenv("APP_ENV", "test")
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-test")
        monkeypatch.setenv("ASSISTANT_ENABLED", "true")
        for provider, _ in _PROVIDER_ROLES:
            monkeypatch.delenv(provider.upper(), raising=False)

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_enabled is True
        assert settings.assistant_answer_provider == "local"

    def test_rejects_local_roles_in_a_test_profile_deploy_without_railway(
        self, monkeypatch, tmp_path
    ):
        """
        GIVEN APP_ENV=test with TESTING unset and no Railway marker (a test-profile deploy,
            so is_deploy is true), the assistant on and one role left local
        WHEN Settings is constructed
        THEN the hosted-roles rule refuses it, naming that role
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="test", railway_name=None)
        monkeypatch.setenv("ASSISTANT_ANSWER_PROVIDER", "local")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_answer_provider must be api"):
            Settings()

    @pytest.mark.parametrize(
        ("profile", "railway_name", "testing", "endpoint"),
        [
            ("dev", "dev", False, "https://eu.api.smith.langchain.com"),
            ("test", "prod", False, "https://eu.api.smith.langchain.com"),
            ("dev", "dev", True, "https://eu.api.smith.langchain.com"),
            ("dev", "dev", False, " HTTPS://EU.API.SMITH.LANGCHAIN.COM/ "),
        ],
    )
    def test_allows_langsmith_tracing_to_the_eu_endpoint_on_a_deployed_service(
        self, monkeypatch, tmp_path, profile, railway_name, testing, endpoint
    ):
        """
        GIVEN a deployed service (the dev profile on Railway dev, or the test profile on Railway
            prod) with every role hosted and LangSmith tracing on with a key, a project and
            the EU endpoint (however it is capitalised or ends)
        WHEN Settings is constructed
        THEN validation passes and the endpoint is kept without spaces or a trailing slash
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile=profile, railway_name=railway_name, testing=testing
        )
        monkeypatch.setenv("ASSISTANT_LANGSMITH_ENABLED", "true")
        monkeypatch.setenv("ASSISTANT_LANGSMITH_API_KEY", "lsv2_test")  # pragma: allowlist secret
        monkeypatch.setenv("ASSISTANT_LANGSMITH_ENDPOINT", endpoint)
        monkeypatch.setenv("ASSISTANT_LANGSMITH_PROJECT", "become-assistant-dev")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_langsmith_enabled is True
        assert settings.assistant_langsmith_endpoint == endpoint.strip().rstrip("/")

    @pytest.mark.parametrize(
        "endpoint",
        [
            "https://api.smith.langchain.com",
            "https://eu.api.smith.langchain.com.example.com",
            "http://eu.api.smith.langchain.com",
            "",
        ],
    )
    def test_rejects_langsmith_tracing_to_another_endpoint_on_a_deployed_service(
        self, monkeypatch, tmp_path, endpoint
    ):
        """
        GIVEN a deployed service with LangSmith tracing on and an endpoint that is not the EU one
        WHEN Settings is constructed
        THEN validation fails, naming assistant_langsmith_endpoint
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("ASSISTANT_LANGSMITH_ENABLED", "true")
        monkeypatch.setenv("ASSISTANT_LANGSMITH_API_KEY", "lsv2_test")  # pragma: allowlist secret
        monkeypatch.setenv("ASSISTANT_LANGSMITH_ENDPOINT", endpoint)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_langsmith_endpoint must be the EU"):
            Settings()

    @pytest.mark.parametrize(
        "project", ["", "   ", "become-assistant-local", "Become-Assistant-Local"]
    )
    def test_rejects_langsmith_tracing_without_a_project_on_a_deployed_service(
        self, monkeypatch, tmp_path, project
    ):
        """
        GIVEN a deployed service with LangSmith tracing on and an empty, blank or local-default
            project, the default in any case
        WHEN Settings is constructed
        THEN validation fails, naming assistant_langsmith_project
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("ASSISTANT_LANGSMITH_ENABLED", "true")
        monkeypatch.setenv("ASSISTANT_LANGSMITH_API_KEY", "lsv2_test")  # pragma: allowlist secret
        monkeypatch.setenv("ASSISTANT_LANGSMITH_PROJECT", project)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_langsmith_project must be set"):
            Settings()

    def test_strips_whitespace_from_the_langsmith_project(self, monkeypatch, tmp_path):
        """
        GIVEN a deployed service with LangSmith tracing on and a project name with spaces around it
        WHEN Settings is constructed
        THEN the project is stored without them, so the traces land in the named project
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("ASSISTANT_LANGSMITH_ENABLED", "true")
        monkeypatch.setenv("ASSISTANT_LANGSMITH_API_KEY", "lsv2_test")  # pragma: allowlist secret
        monkeypatch.setenv("ASSISTANT_LANGSMITH_PROJECT", "  become-assistant-dev  ")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_langsmith_project == "become-assistant-dev"

    @pytest.mark.parametrize("switch", _LANGSMITH_LIBRARY_SWITCHES)
    @pytest.mark.parametrize("tracing_enabled", ["true", "false"])
    @pytest.mark.parametrize("value", ["true", "1", " YES "])
    def test_rejects_a_langsmith_library_switch_on_a_deployed_service(
        self, monkeypatch, tmp_path, switch, tracing_enabled, value
    ):
        """
        GIVEN a deployed service where a LangSmith library switch is true, 1 or yes, with the
            assistant's own tracing setting on or off
        WHEN Settings is constructed
        THEN validation fails and points to ASSISTANT_LANGSMITH_ENABLED, since the library
            would trace for any call, bypassing that setting
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("ASSISTANT_LANGSMITH_ENABLED", tracing_enabled)
        monkeypatch.setenv("ASSISTANT_LANGSMITH_API_KEY", "lsv2_test")  # pragma: allowlist secret
        monkeypatch.setenv(switch, value)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="use ASSISTANT_LANGSMITH_ENABLED instead"):
            Settings()

    @pytest.mark.parametrize("first", ["", "false"])
    def test_rejects_a_later_langsmith_switch_behind_a_blank_or_false_first_one(
        self, monkeypatch, tmp_path, first
    ):
        """
        GIVEN a deployed service where LANGSMITH_TRACING_V2 is blank or false and
            LANGSMITH_TRACING is true (the library reads the blank case as on; the
            false case is refused too, which is stricter than the library)
        WHEN Settings is constructed
        THEN validation fails, since no name hides another
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("LANGSMITH_TRACING_V2", first)
        monkeypatch.setenv("LANGSMITH_TRACING", "true")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="use ASSISTANT_LANGSMITH_ENABLED instead"):
            Settings()

    @pytest.mark.parametrize("name", _LANGSMITH_RUNS_ENDPOINTS)
    def test_rejects_langsmith_runs_endpoints_on_a_deployed_service(
        self, monkeypatch, tmp_path, name
    ):
        """
        GIVEN a deployed service where a LangSmith RUNS_ENDPOINTS list is set
        WHEN Settings is constructed
        THEN validation fails, since the library would send runs there whatever the settings say
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv(name, '[{"api_url": "https://elsewhere.example.test"}]')

        # WHEN/THEN
        with pytest.raises(ValidationError, match="_RUNS_ENDPOINTS must not be set"):
            Settings()

    @pytest.mark.parametrize("value", ["false", "", "0"])
    def test_allows_a_langsmith_library_switch_that_is_not_true_on_a_deployed_service(
        self, monkeypatch, tmp_path, value
    ):
        """
        GIVEN a deployed service where a LangSmith library switch is false, empty or 0
        WHEN Settings is constructed
        THEN validation passes, since the library does not read it as on
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("LANGSMITH_TRACING", value)

        # WHEN/THEN
        assert Settings().langsmith_tracing == value

    def test_allows_a_langsmith_library_switch_on_a_laptop(self, monkeypatch, tmp_path):
        """
        GIVEN the dev profile with no Railway marker, the assistant on and LANGSMITH_TRACING true
        WHEN Settings is constructed
        THEN validation passes, since the tracing scope overrides the switch
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("ASSISTANT_ENABLED", "true")
        monkeypatch.setenv("LANGSMITH_TRACING", "true")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.langsmith_tracing == "true"

    @pytest.mark.parametrize(
        ("profile", "railway_name", "testing"),
        [
            ("dev", "dev", False),
            ("test", "prod", False),
            ("test", None, False),
            ("dev", "dev", True),
        ],
    )
    def test_rejects_an_empty_vector_database_url_on_a_deployed_service(
        self, monkeypatch, tmp_path, profile, railway_name, testing
    ):
        """
        GIVEN a deployed service, or a Railway process with TESTING set, with the assistant
            on and no ASSISTANT_VECTOR_DB_URL
        WHEN Settings is constructed
        THEN validation fails, naming assistant_vector_db_url
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile=profile, railway_name=railway_name, testing=testing
        )
        monkeypatch.setenv("ASSISTANT_VECTOR_DB_URL", "")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_vector_db_url must be set"):
            Settings()

    @pytest.mark.parametrize("shared_with", ["DATABASE_URL", "MIGRATION_DATABASE_URL"])
    @pytest.mark.parametrize(
        "vector_url",
        [
            f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}@host:5432/db?sslmode=require",
            f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}@HOST.:5432/db?sslmode=require",
            f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}@host/db?sslmode=require",
        ],
        ids=["app-url-other-driver", "host-case-and-dot", "default-port"],
    )
    def test_rejects_a_vector_database_that_is_the_application_database(
        self, monkeypatch, tmp_path, shared_with, vector_url
    ):
        """
        GIVEN a deployed dev service whose ASSISTANT_VECTOR_DB_URL names the same host, port
            and database as DATABASE_URL or MIGRATION_DATABASE_URL, whatever the driver,
            host spelling, port notation or credentials
        WHEN Settings is constructed
        THEN validation fails, and the message echoes no part of any URL
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("ASSISTANT_VECTOR_DB_URL", vector_url)
        if shared_with == "MIGRATION_DATABASE_URL":
            # Move the app URL off the shared database so only the migration URL matches.
            monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@other-host:5432/appdb")
            monkeypatch.setenv("MIGRATION_DATABASE_URL", _DEPLOYED_DATABASE_URL)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_vector_db_url must not") as excinfo:
            Settings()
        message = str(excinfo.value)
        assert _VECTOR_PASSWORD not in message
        assert "corpus_reader" not in message
        assert "host:5432" not in message

    @pytest.mark.parametrize(
        "vector_url",
        [
            f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}@host:5432/corpus"
            "?sslmode=require",
            f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}@other-host:5432/db"
            "?sslmode=require",
            f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}@host:5433/db?sslmode=require",
        ],
        ids=["other-database", "other-host", "other-port"],
    )
    def test_allows_a_vector_database_that_differs_from_the_application_database(
        self, monkeypatch, tmp_path, vector_url
    ):
        """
        GIVEN a deployed dev service whose vector URL differs from DATABASE_URL in the
            database name, the host or the port
        WHEN Settings is constructed
        THEN validation passes
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("ASSISTANT_VECTOR_DB_URL", vector_url)

        # WHEN/THEN
        assert Settings().assistant_vector_db_url == vector_url

    def test_skips_the_same_database_comparison_for_a_non_postgres_migration_url(
        self, monkeypatch, tmp_path
    ):
        """
        GIVEN a deployed dev service whose MIGRATION_DATABASE_URL is not a PostgreSQL URL
        WHEN Settings is constructed with a valid vector URL
        THEN validation passes, since there is nothing to compare against
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("MIGRATION_DATABASE_URL", "sqlite:///./become.db")

        # WHEN/THEN
        assert Settings().assistant_enabled is True

    @pytest.mark.parametrize(
        "query",
        ["", "?sslmode=disable", "?sslmode=allow", "?sslmode=prefer", "?application_name=x"],
        ids=["no-query", "disable", "allow", "prefer", "no-sslmode"],
    )
    def test_rejects_a_vector_database_url_without_tls(self, monkeypatch, tmp_path, query):
        """
        GIVEN a deployed dev service whose vector URL does not demand TLS
        WHEN Settings is constructed
        THEN validation fails naming assistant_vector_db_url, and the message echoes no part
            of the URL
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv(
            "ASSISTANT_VECTOR_DB_URL",
            f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}@corpus-db:5432/corpus{query}",
        )

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_vector_db_url must require TLS") as e:
            Settings()
        assert _VECTOR_PASSWORD not in str(e.value)
        assert "corpus-db" not in str(e.value)

    @pytest.mark.parametrize("mode", ["require", "verify-ca", "verify-full"])
    def test_allows_a_vector_database_url_that_demands_tls(self, monkeypatch, tmp_path, mode):
        """
        GIVEN a deployed dev service whose vector URL carries sslmode require, verify-ca
            or verify-full
        WHEN Settings is constructed
        THEN validation passes
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv(
            "ASSISTANT_VECTOR_DB_URL",
            f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}@corpus-db:5432/corpus"
            f"?sslmode={mode}",
        )

        # WHEN/THEN
        assert Settings().assistant_enabled is True

    def test_rejects_an_unparseable_vector_database_url_without_echoing_it(
        self, monkeypatch, tmp_path
    ):
        """
        GIVEN a deployed dev service whose vector URL is not a URL
        WHEN Settings is constructed
        THEN validation fails naming assistant_vector_db_url, with the value left out
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("ASSISTANT_VECTOR_DB_URL", f"not-a-url-{_VECTOR_PASSWORD}")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_vector_db_url must be") as excinfo:
            Settings()
        assert _VECTOR_PASSWORD not in str(excinfo.value)

    @pytest.mark.parametrize(
        "vector_url",
        [
            f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}/corpus?sslmode=require",
            f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}?sslmode=require",
        ],
        ids=["password-then-path", "password-then-query"],
    )
    def test_does_not_leak_the_password_of_a_vector_url_that_fails_to_parse(
        self, monkeypatch, tmp_path, vector_url
    ):
        """
        GIVEN a deployed dev service whose vector URL makes SQLAlchemy raise a plain
            ValueError (the password read as a port)
        WHEN Settings is constructed
        THEN validation fails naming assistant_vector_db_url, and the error holds no part
            of the URL
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("ASSISTANT_VECTOR_DB_URL", vector_url)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_vector_db_url must be") as excinfo:
            Settings()
        assert _VECTOR_PASSWORD not in str(excinfo.value)
        assert "corpus_reader" not in str(excinfo.value)

    @pytest.mark.parametrize("variable", ["DATABASE_URL", "MIGRATION_DATABASE_URL"])
    def test_skips_the_comparison_for_an_application_url_that_fails_to_parse(
        self, monkeypatch, tmp_path, variable
    ):
        """
        GIVEN a deployed dev service whose DATABASE_URL or MIGRATION_DATABASE_URL makes
            SQLAlchemy raise a plain ValueError, and a valid vector URL
        WHEN Settings is constructed
        THEN validation passes without raising and the secret never reaches an error
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv(variable, f"postgresql+psycopg://app:{_VECTOR_PASSWORD}/appdb")

        # WHEN/THEN
        assert Settings().assistant_vector_db_url == _VECTOR_URL

    @pytest.mark.parametrize(
        "vector_url",
        [
            f"postgresql://corpus_reader:{_VECTOR_PASSWORD}@corpus-db:5432/corpus?sslmode=require",
            f"postgresql+asyncpg://corpus_reader:{_VECTOR_PASSWORD}@corpus-db:5432/corpus"
            "?sslmode=require",
            f"postgresql+psycopg2://corpus_reader:{_VECTOR_PASSWORD}@corpus-db:5432/corpus"
            "?sslmode=require",
            f"mysql://corpus_reader:{_VECTOR_PASSWORD}@corpus-db:3306/corpus",
            "sqlite:///corpus.db",
        ],
        ids=["bare-postgresql", "asyncpg", "psycopg2", "mysql", "sqlite"],
    )
    def test_rejects_a_vector_url_the_vector_store_cannot_connect_with(
        self, monkeypatch, tmp_path, vector_url
    ):
        """
        GIVEN a deployed dev service whose vector URL is not postgresql+psycopg://, the
            driver the vector store's async engine needs
        WHEN Settings is constructed
        THEN validation fails at boot naming postgresql+psycopg, with no part of the URL
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("ASSISTANT_VECTOR_DB_URL", vector_url)

        # WHEN/THEN
        with pytest.raises(ValidationError, match=r"must be a postgresql\+psycopg:// URL") as e:
            Settings()
        assert _VECTOR_PASSWORD not in str(e.value)
        assert "corpus-db" not in str(e.value)

    @pytest.mark.parametrize(
        "authority",
        ["corpus_reader:{pw}@corpus-db:5432", "corpus_reader:{pw}@corpus-db:5432/"],
        ids=["no-path", "empty-path"],
    )
    def test_rejects_a_vector_url_without_a_database_name(self, monkeypatch, tmp_path, authority):
        """
        GIVEN a deployed dev service whose vector URL names no database
        WHEN Settings is constructed
        THEN validation fails saying the URL must name the corpus database, and the message
            echoes no part of the URL
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv(
            "ASSISTANT_VECTOR_DB_URL",
            f"postgresql+psycopg://{authority.format(pw=_VECTOR_PASSWORD)}?sslmode=require",
        )

        # WHEN/THEN
        with pytest.raises(ValidationError, match="must name the corpus database") as excinfo:
            Settings()
        assert _VECTOR_PASSWORD not in str(excinfo.value)
        assert "corpus-db" not in str(excinfo.value)

    @pytest.mark.parametrize(
        "override",
        ["host=app-db", "hostaddr=10.0.0.5", "port=5433", "dbname=appdb", "service=app"],
    )
    def test_rejects_a_vector_url_whose_query_overrides_the_connection_target(
        self, monkeypatch, tmp_path, override
    ):
        """
        GIVEN a deployed dev service whose vector URL carries a libpq host, hostaddr, port,
            dbname or service parameter, which libpq lets win over the URL's own parts
        WHEN Settings is constructed
        THEN validation fails telling the operator to put them in the URL, and the message
            echoes no part of the URL
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv(
            "ASSISTANT_VECTOR_DB_URL",
            f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}@/corpus"
            f"?{override}&sslmode=require",
        )

        # WHEN/THEN
        with pytest.raises(ValidationError, match="must not carry host, hostaddr") as excinfo:
            Settings()
        assert "in the URL itself" in str(excinfo.value)
        assert _VECTOR_PASSWORD not in str(excinfo.value)
        assert "app-db" not in str(excinfo.value)

    def test_rejects_a_repeated_sslmode_in_the_vector_url(self, monkeypatch, tmp_path):
        """
        GIVEN a deployed dev service whose vector URL repeats sslmode, which SQLAlchemy
            hands to libpq as one tuple-shaped value that libpq rejects
        WHEN Settings is constructed
        THEN validation fails on the TLS demand, asking for sslmode once
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv(
            "ASSISTANT_VECTOR_DB_URL",
            f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}@corpus-db:5432/corpus"
            "?sslmode=disable&sslmode=require",
        )

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_vector_db_url must require TLS") as e:
            Settings()
        assert "once" in str(e.value)

    @pytest.mark.parametrize(
        "authority",
        ["corpus_reader:{pw}@/corpus", "/corpus"],
        ids=["credentials-no-host", "no-authority"],
    )
    def test_rejects_a_vector_url_without_a_host(self, monkeypatch, tmp_path, authority):
        """
        GIVEN a deployed dev service whose vector URL names no host, which libpq would fill
            in from the environment or a local socket
        WHEN Settings is constructed
        THEN validation fails saying the URL must name the host, and the message echoes no
            part of the URL
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv(
            "ASSISTANT_VECTOR_DB_URL",
            f"postgresql+psycopg://{authority.format(pw=_VECTOR_PASSWORD)}?sslmode=require",
        )

        # WHEN/THEN
        with pytest.raises(ValidationError, match="must name the corpus database host") as e:
            Settings()
        assert _VECTOR_PASSWORD not in str(e.value)
        assert "corpus_reader" not in str(e.value)

    def test_rejects_a_vector_url_with_several_hosts(self, monkeypatch, tmp_path):
        """
        GIVEN a deployed dev service whose vector URL lists several hosts, which libpq
            tries in turn and which defeats the same-database comparison
        WHEN Settings is constructed
        THEN validation fails saying the URL must name one host, and the message echoes no
            part of the URL
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv(
            "ASSISTANT_VECTOR_DB_URL",
            f"postgresql+psycopg://corpus_reader:{_VECTOR_PASSWORD}@apphost,corpus.internal:5432"
            "/corpus?sslmode=require",
        )

        # WHEN/THEN
        with pytest.raises(ValidationError, match="must name the corpus database host") as e:
            Settings()
        assert _VECTOR_PASSWORD not in str(e.value)
        assert "apphost" not in str(e.value)

    def test_does_not_check_the_vector_database_with_the_assistant_off(self, monkeypatch, tmp_path):
        """
        GIVEN a deployed dev service with the assistant off and an empty vector URL
        WHEN Settings is constructed
        THEN validation passes, since the assistant rules apply only when it is enabled
        """
        # GIVEN
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("ASSISTANT_ENABLED", "false")
        monkeypatch.setenv("ASSISTANT_VECTOR_DB_URL", "")

        # WHEN/THEN
        assert Settings().assistant_enabled is False

    def test_does_not_check_the_vector_database_on_a_laptop(self, monkeypatch, tmp_path):
        """
        GIVEN the dev profile with no Railway marker, the assistant on and a vector URL that
            is the application database with no TLS
        WHEN Settings is constructed
        THEN validation passes, since only a deployed service is held to the rule
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("ASSISTANT_ENABLED", "true")
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/db")
        monkeypatch.setenv("ASSISTANT_VECTOR_DB_URL", "postgresql+psycopg://user:pass@localhost/db")

        # WHEN/THEN
        assert Settings().assistant_enabled is True

    def test_allows_langsmith_tracing_on_a_laptop(self, monkeypatch, tmp_path):
        """
        GIVEN the dev profile with no Railway marker, the assistant on and LangSmith
            tracing on with a key
        WHEN Settings is constructed
        THEN validation passes, since tracing is for local work
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("ASSISTANT_ENABLED", "true")
        monkeypatch.setenv("ASSISTANT_LANGSMITH_ENABLED", "true")
        monkeypatch.setenv("ASSISTANT_LANGSMITH_API_KEY", "lsv2_test")  # pragma: allowlist secret

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_langsmith_enabled is True

    def test_allows_a_hosted_railway_dev_process_with_testing_set(self, monkeypatch, tmp_path):
        """
        GIVEN TESTING=1 alongside Railway environment dev, every role hosted
        WHEN Settings is constructed with assistant_enabled=true
        THEN validation passes
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile="dev", railway_name="dev", testing=True
        )

        # WHEN/THEN
        assert Settings().assistant_enabled is True

    @pytest.mark.parametrize(
        ("profile", "railway_name", "testing"),
        [("dev", "dev", False), ("test", "prod", False), ("dev", "dev", True)],
    )
    @pytest.mark.parametrize(
        "setting",
        [
            "assistant_rate_limit_per_hour",
            "assistant_address_turns_per_hour",
            "assistant_global_turns_per_hour",
        ],
    )
    def test_rejects_a_zero_message_limit_on_a_deployed_service(
        self, monkeypatch, tmp_path, profile, railway_name, testing, setting
    ):
        """
        GIVEN a deployed service (dev profile on Railway dev, test profile on Railway prod),
            TESTING=1 included, with the assistant on and the per-user, the per-address or the
            global message limit set to zero, which would mean no limit
        WHEN Settings is constructed
        THEN validation fails naming that setting
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile=profile, railway_name=railway_name, testing=testing
        )
        monkeypatch.setenv(setting.upper(), "0")

        # WHEN/THEN
        with pytest.raises(ValidationError, match=setting):
            Settings()

    def test_allows_a_zero_message_limit_with_the_assistant_off_or_on_a_laptop(
        self, monkeypatch, tmp_path
    ):
        """
        GIVEN a message limit of zero, once on a deployed service with the assistant off and
            once on a laptop with the assistant on
        WHEN Settings is constructed
        THEN validation passes both times, since only a deployed assistant is held to it
        """
        # GIVEN a deployed service with the assistant off
        self._configure_deployed_assistant(monkeypatch, tmp_path, profile="dev", railway_name="dev")
        monkeypatch.setenv("ASSISTANT_ENABLED", "false")
        monkeypatch.setenv("ASSISTANT_RATE_LIMIT_PER_HOUR", "0")
        monkeypatch.setenv("ASSISTANT_ADDRESS_TURNS_PER_HOUR", "0")
        monkeypatch.setenv("ASSISTANT_GLOBAL_TURNS_PER_HOUR", "0")

        # WHEN/THEN
        settings = Settings()
        assert settings.assistant_enabled is False
        assert settings.assistant_rate_limit_per_hour == 0
        assert settings.assistant_address_turns_per_hour == 0
        assert settings.assistant_global_turns_per_hour == 0

        # GIVEN a laptop with the assistant on
        monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("ASSISTANT_ENABLED", "true")

        # WHEN/THEN
        settings = Settings()
        assert settings.assistant_enabled is True
        assert settings.assistant_rate_limit_per_hour == 0
        assert settings.assistant_address_turns_per_hour == 0
        assert settings.assistant_global_turns_per_hour == 0

    def test_allows_an_address_limit_above_the_global_one_on_a_laptop(self, monkeypatch, tmp_path):
        """
        GIVEN a laptop with the assistant on and a per-address limit above the global one
        WHEN Settings is constructed
        THEN validation passes, since the ordering is held only on a deployed service
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("ASSISTANT_ENABLED", "true")
        monkeypatch.setenv("ASSISTANT_ADDRESS_TURNS_PER_HOUR", "700")
        monkeypatch.setenv("ASSISTANT_GLOBAL_TURNS_PER_HOUR", "600")

        # WHEN/THEN
        assert Settings().assistant_address_turns_per_hour == 700

    def test_prod_with_the_assistant_off_is_unaffected(self, monkeypatch, tmp_path):
        """
        GIVEN a fully configured production service with local roles and the assistant off
        WHEN Settings is constructed
        THEN validation passes, since the assistant rules apply only when it is enabled
        """
        # GIVEN
        self._configure_deployed_assistant(
            monkeypatch, tmp_path, profile="prod", railway_name="prod"
        )
        monkeypatch.setenv("ASSISTANT_ENABLED", "false")
        monkeypatch.setenv("ASSISTANT_ANSWER_PROVIDER", "local")

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_enabled is False

    def test_laptop_keeps_local_roles(self, monkeypatch, tmp_path):
        """
        GIVEN the dev profile with no Railway marker, the assistant on and every role local
        WHEN Settings is constructed
        THEN validation passes
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.setenv("SECRET_KEY", "irrelevant-for-dev")
        monkeypatch.setenv("ASSISTANT_ENABLED", "true")
        for provider, _ in _PROVIDER_ROLES:
            monkeypatch.delenv(provider.upper(), raising=False)

        # WHEN
        settings = Settings()

        # THEN
        assert settings.assistant_enabled is True
        assert settings.assistant_answer_provider == "local"

    def test_private_corpus_manifest_defaults_to_none(self, monkeypatch, tmp_path):
        """
        GIVEN Settings without an explicit override and no .env file in reach
        WHEN constructed
        THEN assistant_private_corpus_manifest defaults to None
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("ASSISTANT_PRIVATE_CORPUS_MANIFEST", raising=False)

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.assistant_private_corpus_manifest is None

    def test_answer_model_settings_have_local_defaults(self, monkeypatch, tmp_path):
        """
        GIVEN Settings without an explicit override and no .env file in reach
        WHEN constructed
        THEN the answer model targets the local :8084 server, apart from the :8081
             query-transform model, with an 800-token answer cap, a 2048-token query cap
             and k=3 retrieval
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        for name in (
            "ASSISTANT_ANSWER_LLM_BASE_URL",
            "ASSISTANT_ANSWER_LLM_MODEL",
            "ASSISTANT_ANSWER_MAX_TOKENS",
            "ASSISTANT_QUERY_MAX_TOKENS",
            "ASSISTANT_RETRIEVAL_K",
        ):
            monkeypatch.delenv(name, raising=False)

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.assistant_answer_llm_base_url == "http://127.0.0.1:8084/v1"
        assert settings.assistant_answer_llm_model == "Qwen/Qwen3.5-9B"
        assert settings.assistant_answer_max_tokens == 800
        assert settings.assistant_query_max_tokens == 2048
        assert settings.assistant_retrieval_k == 3

    @pytest.mark.parametrize(
        "field",
        ["assistant_answer_max_tokens", "assistant_query_max_tokens", "assistant_retrieval_k"],
    )
    @pytest.mark.parametrize("value", [0, -1])
    def test_rejects_a_non_positive_answer_limit(self, field, value, monkeypatch, tmp_path):
        """
        GIVEN a non-positive answer or query token cap, or retrieval k
        WHEN Settings is constructed
        THEN it is refused, naming the field
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN/THEN
        with pytest.raises(ValidationError, match=field):
            Settings(secret_key="test-secret-key", **{field: value})

    @pytest.mark.parametrize(
        ("field", "ceiling"),
        [
            ("assistant_max_history_turns", MAX_HISTORY_ENTRIES // 2),
            ("assistant_max_message_chars", MAX_MESSAGE_CHARS),
        ],
    )
    def test_request_limits_stop_at_the_schema_ceilings(
        self, field, ceiling, monkeypatch, tmp_path
    ):
        """
        GIVEN the history and message limits, which the chat service applies on top of
              the request schema's hard caps
        WHEN Settings is constructed with the ceiling, one above it, and zero
        THEN the ceiling is accepted and the other two are refused, naming the field
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN/THEN
        assert getattr(Settings(secret_key="test-secret-key", **{field: ceiling}), field) == ceiling
        for refused in (ceiling + 1, 0):
            with pytest.raises(ValidationError, match=field):
                Settings(secret_key="test-secret-key", **{field: refused})

    def test_rate_limit_accepts_zero_and_rejects_a_negative_value(self, monkeypatch, tmp_path):
        """
        GIVEN an hourly message limit of zero, which means no limit, and one below it
        WHEN Settings is constructed
        THEN zero is accepted and the negative value is refused, naming the field
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN/THEN
        assert Settings(secret_key="test-secret-key", assistant_rate_limit_per_hour=0)
        with pytest.raises(ValidationError, match="assistant_rate_limit_per_hour"):
            Settings(secret_key="test-secret-key", assistant_rate_limit_per_hour=-1)

    def test_global_ceiling_defaults_to_600_accepts_zero_and_rejects_a_negative_value(
        self, monkeypatch, tmp_path
    ):
        """
        GIVEN Settings without an override for the global hourly ceiling, one set to zero,
            which means no ceiling, and one below it
        WHEN Settings is constructed
        THEN the default is 600, zero is accepted and the negative value is refused
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN/THEN
        assert Settings(secret_key="test-secret-key").assistant_global_turns_per_hour == 600
        assert (
            Settings(
                secret_key="test-secret-key", assistant_global_turns_per_hour=0
            ).assistant_global_turns_per_hour
            == 0
        )
        with pytest.raises(ValidationError, match="assistant_global_turns_per_hour"):
            Settings(secret_key="test-secret-key", assistant_global_turns_per_hour=-1)

    def test_concurrent_turns_default_to_eight_and_must_be_above_zero(self, monkeypatch, tmp_path):
        """
        GIVEN Settings without an override for the concurrent turn cap, and one set to zero
        WHEN Settings is constructed
        THEN the default is 8 and zero is refused, naming the field
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN/THEN
        assert Settings(secret_key="test-secret-key").assistant_max_concurrent_turns == 8
        with pytest.raises(ValidationError, match="assistant_max_concurrent_turns"):
            Settings(secret_key="test-secret-key", assistant_max_concurrent_turns=0)

    def test_mode_defaults_to_workflow_and_the_others_stay_selectable(self, monkeypatch, tmp_path):
        """
        GIVEN Settings without an override for the mode and no .env file in reach
        WHEN constructed, and constructed again with each of the other two modes
        THEN the default is workflow, the only mode that has been measured, and agent and
             hybrid are still accepted
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("ASSISTANT_MODE", raising=False)

        # WHEN
        default = Settings(secret_key="test-secret-key")

        # THEN
        assert default.assistant_mode == "workflow"
        for mode in ("agent", "hybrid"):
            assert (
                Settings(secret_key="test-secret-key", assistant_mode=mode).assistant_mode == mode
            )
        with pytest.raises(ValidationError, match="assistant_mode"):
            Settings(secret_key="test-secret-key", assistant_mode="chatty")

    def test_tool_call_limit_defaults_to_four(self, monkeypatch, tmp_path):
        """
        GIVEN Settings without an override for the tool-call limit and no .env file in reach
        WHEN constructed
        THEN one turn may make four tool calls
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("ASSISTANT_MAX_TOOL_CALLS", raising=False)

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.assistant_max_tool_calls == 4

    @pytest.mark.parametrize("value", [0, -1])
    def test_rejects_a_non_positive_tool_call_limit(self, value, monkeypatch, tmp_path):
        """
        GIVEN a tool-call limit of zero or below
        WHEN Settings is constructed
        THEN it is refused, naming the field, because an agent that can call nothing, or
             one that always falls back, is a misconfiguration
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_max_tool_calls"):
            Settings(secret_key="test-secret-key", assistant_max_tool_calls=value)

    def test_accepts_a_tool_call_limit_of_one(self, monkeypatch, tmp_path):
        """
        GIVEN the smallest positive tool-call limit
        WHEN Settings is constructed
        THEN it is accepted and keeps that value
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN
        settings = Settings(secret_key="test-secret-key", assistant_max_tool_calls=1)

        # THEN
        assert settings.assistant_max_tool_calls == 1

    def test_turn_timeout_defaults_to_three_minutes(self, monkeypatch, tmp_path):
        """
        GIVEN Settings without an override for the turn timeout and no .env file in reach
        WHEN constructed
        THEN one assistant turn may take 180 seconds
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("ASSISTANT_TURN_TIMEOUT_SECONDS", raising=False)

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.assistant_turn_timeout_seconds == 180.0

    @pytest.mark.parametrize("value", [0, 0.0, -1.5])
    def test_rejects_a_non_positive_turn_timeout(self, value, monkeypatch, tmp_path):
        """
        GIVEN a turn timeout of zero or below
        WHEN Settings is constructed
        THEN it is refused, naming the field, because asyncio.timeout(0) would expire
             every turn at once
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_turn_timeout_seconds"):
            Settings(secret_key="test-secret-key", assistant_turn_timeout_seconds=value)

    def test_first_byte_timeout_defaults_to_ninety_seconds(self, monkeypatch, tmp_path):
        """
        GIVEN Settings without an override for the first-byte timeout and no .env file in reach
        WHEN constructed
        THEN the work before a response's first byte may take 90 seconds, under the 100 seconds
             after which Cloudflare answers 524
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("ASSISTANT_FIRST_BYTE_TIMEOUT_SECONDS", raising=False)

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.assistant_first_byte_timeout_seconds == 90.0

    def test_first_byte_timeout_may_exceed_the_turn_timeout(self, monkeypatch, tmp_path):
        """
        GIVEN a first-byte timeout above the turn timeout, as an existing deployment with a
             short turn timeout would have
        WHEN Settings is constructed
        THEN it is accepted, because no deployed value may stop validating
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN
        settings = Settings(
            secret_key="test-secret-key",
            assistant_turn_timeout_seconds=30.0,
            assistant_first_byte_timeout_seconds=90.0,
        )

        # THEN
        assert settings.assistant_turn_timeout_seconds == 30.0
        assert settings.assistant_first_byte_timeout_seconds == 90.0

    @pytest.mark.parametrize("value", [0, 0.0, -1.5])
    def test_rejects_a_non_positive_first_byte_timeout(self, value, monkeypatch, tmp_path):
        """
        GIVEN a first-byte timeout of zero or below
        WHEN Settings is constructed
        THEN it is refused, naming the field, because every turn would expire at once
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_first_byte_timeout_seconds"):
            Settings(secret_key="test-secret-key", assistant_first_byte_timeout_seconds=value)

    @pytest.mark.parametrize(
        ("field", "ceiling", "above"),
        [
            ("assistant_query_max_tokens", 8192, 8193),
            ("assistant_answer_max_tokens", 4096, 4097),
            ("assistant_retrieval_k", 20, 21),
            ("assistant_max_tool_calls", 16, 17),
            ("assistant_max_concurrent_turns", 64, 65),
            ("assistant_llm_timeout_seconds", 600, 600.5),
            ("assistant_turn_timeout_seconds", 600, 600.5),
            ("assistant_first_byte_timeout_seconds", 99.9, 100.0),
        ],
    )
    def test_numeric_limits_stop_at_their_ceilings(
        self, field, ceiling, above, monkeypatch, tmp_path
    ):
        """
        GIVEN a numeric assistant limit set to its ceiling, and one set just above it
        WHEN Settings is constructed
        THEN the ceiling is accepted and the value above it is refused, naming the field
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN
        at_ceiling = Settings(secret_key="test-secret-key", **{field: ceiling})

        # THEN
        assert getattr(at_ceiling, field) == ceiling
        with pytest.raises(ValidationError, match=field):
            Settings(secret_key="test-secret-key", **{field: above})

    @pytest.mark.parametrize("value", [0, 0.0, -1.5])
    def test_rejects_a_non_positive_llm_timeout(self, value, monkeypatch, tmp_path):
        """
        GIVEN a model request timeout of zero or below
        WHEN Settings is constructed
        THEN it is refused, naming the field, because every model call would time out at once
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_llm_timeout_seconds"):
            Settings(secret_key="test-secret-key", assistant_llm_timeout_seconds=value)

    def test_llm_timeout_accepts_a_small_positive_value(self, monkeypatch, tmp_path):
        """
        GIVEN a model request timeout just above zero
        WHEN Settings is constructed
        THEN it is accepted, so the lower bound is exclusive and sits at zero
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN
        settings = Settings(secret_key="test-secret-key", assistant_llm_timeout_seconds=0.001)

        # THEN
        assert settings.assistant_llm_timeout_seconds == 0.001

    def test_llm_timeout_defaults_to_two_minutes(self, monkeypatch, tmp_path):
        """
        GIVEN Settings without an override for the model request timeout and no .env file
              in reach
        WHEN constructed
        THEN one model request may take 120 seconds
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("ASSISTANT_LLM_TIMEOUT_SECONDS", raising=False)

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.assistant_llm_timeout_seconds == 120.0

    def test_stream_heartbeat_defaults_to_fifteen_seconds(self, monkeypatch, tmp_path):
        """
        GIVEN Settings without an override for the stream heartbeat and no .env file in reach
        WHEN constructed
        THEN a waiting stream sends a keep-alive comment every 15 seconds
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("ASSISTANT_STREAM_HEARTBEAT_SECONDS", raising=False)

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.assistant_stream_heartbeat_seconds == 15.0

    @pytest.mark.parametrize("value", [100.0, 150])
    def test_rejects_a_stream_heartbeat_at_the_proxys_idle_cutoff_or_above(
        self, value, monkeypatch, tmp_path
    ):
        """
        GIVEN a stream heartbeat of 100 seconds or more, the idle time after which Cloudflare
             answers 524
        WHEN Settings is constructed
        THEN it is refused, naming the field, because the keep-alive would come too late
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_stream_heartbeat_seconds"):
            Settings(secret_key="test-secret-key", assistant_stream_heartbeat_seconds=value)

    def test_accepts_a_stream_heartbeat_just_under_the_cutoff(self, monkeypatch, tmp_path):
        """
        GIVEN a stream heartbeat of 99 seconds
        WHEN Settings is constructed
        THEN it is accepted and keeps that value
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN
        settings = Settings(secret_key="test-secret-key", assistant_stream_heartbeat_seconds=99.0)

        # THEN
        assert settings.assistant_stream_heartbeat_seconds == 99.0

    @pytest.mark.parametrize("value", [0, 0.0, -1.5])
    def test_rejects_a_non_positive_stream_heartbeat(self, value, monkeypatch, tmp_path):
        """
        GIVEN a stream heartbeat of zero or below
        WHEN Settings is constructed
        THEN it is refused, naming the field, because the stream would send nothing else
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_stream_heartbeat_seconds"):
            Settings(secret_key="test-secret-key", assistant_stream_heartbeat_seconds=value)

    def test_langsmith_tracing_is_off_by_default(self, monkeypatch, tmp_path):
        """
        GIVEN Settings without an explicit override and no .env file in reach
        WHEN constructed
        THEN LangSmith tracing is off and has no API key
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("ASSISTANT_LANGSMITH_ENABLED", raising=False)
        monkeypatch.delenv("ASSISTANT_LANGSMITH_API_KEY", raising=False)

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.assistant_langsmith_enabled is False
        assert settings.assistant_langsmith_api_key is None

    def test_the_langsmith_api_key_is_not_shown_in_the_settings_representation(
        self, monkeypatch, tmp_path
    ):
        """
        GIVEN Settings with a LangSmith key
        WHEN it is turned into text
        THEN the key appears in neither repr nor str
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        key = "lsv2_visible_if_leaked"  # pragma: allowlist secret
        settings = Settings(
            secret_key="test-secret-key",
            assistant_langsmith_enabled=True,
            assistant_langsmith_api_key=key,
        )

        # WHEN/THEN
        assert key not in repr(settings)
        assert key not in str(settings)
        assert settings.assistant_langsmith_api_key.get_secret_value() == key

    @pytest.mark.parametrize("api_key", [None, "", "   "])
    def test_rejects_langsmith_tracing_without_an_api_key(self, api_key, monkeypatch, tmp_path):
        """
        GIVEN LangSmith tracing switched on with no key, an empty key and a blank key
        WHEN Settings is constructed
        THEN each is refused, naming the key
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("ASSISTANT_LANGSMITH_ENABLED", raising=False)
        monkeypatch.delenv("ASSISTANT_LANGSMITH_API_KEY", raising=False)

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_langsmith_api_key"):
            Settings(
                secret_key="test-secret-key",
                assistant_langsmith_enabled=True,
                assistant_langsmith_api_key=api_key,
            )

    def test_accepts_langsmith_tracing_with_an_api_key(self, monkeypatch, tmp_path):
        """
        GIVEN LangSmith tracing switched on with a key
        WHEN Settings is constructed
        THEN validation passes
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("ASSISTANT_LANGSMITH_ENABLED", raising=False)
        monkeypatch.delenv("ASSISTANT_LANGSMITH_API_KEY", raising=False)

        # WHEN
        settings = Settings(
            secret_key="test-secret-key",
            assistant_langsmith_enabled=True,
            assistant_langsmith_api_key="lsv2_test",  # pragma: allowlist secret
        )

        # THEN
        assert settings.assistant_langsmith_enabled is True

    def test_a_missing_key_is_fine_while_tracing_is_off(self, monkeypatch, tmp_path):
        """
        GIVEN LangSmith tracing switched off and no key
        WHEN Settings is constructed
        THEN validation passes, since the key is only needed to trace
        """
        # GIVEN
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("ASSISTANT_LANGSMITH_ENABLED", raising=False)
        monkeypatch.delenv("ASSISTANT_LANGSMITH_API_KEY", raising=False)

        # WHEN
        settings = Settings(
            secret_key="test-secret-key",
            assistant_langsmith_enabled=False,
            assistant_langsmith_api_key=None,
        )

        # THEN
        assert settings.assistant_langsmith_enabled is False


@pytest.fixture
def provider_env(monkeypatch, tmp_path) -> None:
    """Keep a developer's own .env and shell out of the provider settings tests."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ASSISTANT_API_KEY_OVH", raising=False)
    for provider, _ in _PROVIDER_ROLES:
        monkeypatch.delenv(provider.upper(), raising=False)


@pytest.mark.usefixtures("provider_env")
class TestAssistantProviderSettings:
    """Each model role runs locally or through the hosted API, and api mode needs a key."""

    def test_every_role_is_local_by_default_without_a_key(self):
        """
        GIVEN Settings with no override and no key in reach
        WHEN constructed
        THEN all three roles are local and no key is held
        """
        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.assistant_answer_provider == "local"
        assert settings.assistant_llm_provider == "local"
        assert settings.assistant_embedding_provider == "local"
        assert settings.assistant_api_key_ovh is None

    @pytest.mark.parametrize(("provider", "url"), _PROVIDER_ROLES)
    @pytest.mark.parametrize("api_key", [None, "", "   "])
    def test_rejects_api_mode_without_a_key(self, provider, url, api_key):
        """
        GIVEN one role in api mode with a remote URL and no key, an empty key or a blank key
        WHEN Settings is constructed
        THEN it is refused, naming the key and the role's provider setting
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match=f"assistant_api_key_ovh.*{provider}"):
            Settings(
                secret_key="test-secret-key",
                assistant_api_key_ovh=api_key,
                **{provider: "api", url: _REMOTE_URL},
            )

    @pytest.mark.parametrize(("provider", "url"), _PROVIDER_ROLES)
    def test_accepts_api_mode_with_a_key_and_a_remote_url(self, provider, url):
        """
        GIVEN one role in api mode with a key and a remote https URL
        WHEN Settings is constructed
        THEN validation passes and the key is held as a secret
        """
        # WHEN
        settings = Settings(
            secret_key="test-secret-key",
            assistant_api_key_ovh=_FAKE_KEY,
            **{provider: "api", url: _REMOTE_URL},
        )

        # THEN
        assert getattr(settings, provider) == "api"
        assert settings.assistant_api_key_ovh is not None
        assert settings.assistant_api_key_ovh.get_secret_value() == _FAKE_KEY
        assert _FAKE_KEY not in repr(settings)

    @pytest.mark.parametrize(("provider", "url"), _PROVIDER_ROLES)
    @pytest.mark.parametrize(
        "loopback",
        [
            "https://127.0.0.1:8081/v1",
            "https://127.0.0.2/v1",
            "https://localhost:8081/v1",
            "https://[::1]/v1",
        ],
    )
    def test_rejects_api_mode_with_a_loopback_url(self, provider, url, loopback):
        """
        GIVEN one role in api mode with a key but a loopback base URL, even an https one
              or a loopback address other than 127.0.0.1
        WHEN Settings is constructed
        THEN it is refused, naming the role's URL setting, because the key would go to a
             local server that ignores it
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match=f"{url}.*loopback"):
            Settings(
                secret_key="test-secret-key",
                assistant_api_key_ovh=_FAKE_KEY,
                **{provider: "api", url: loopback},
            )

    @pytest.mark.parametrize(("provider", "url"), _PROVIDER_ROLES)
    def test_rejects_api_mode_over_cleartext_http(self, provider, url):
        """
        GIVEN one role in api mode with a key and a remote URL that is plain http
        WHEN Settings is constructed
        THEN it is refused, naming the role's URL setting, because the key and every
             prompt would cross the network unencrypted
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match=f"{url}.*https"):
            Settings(
                secret_key="test-secret-key",
                assistant_api_key_ovh=_FAKE_KEY,
                **{provider: "api", url: "http://api.example.com/v1"},
            )

    @pytest.mark.parametrize(("provider", "url"), _PROVIDER_ROLES)
    @pytest.mark.parametrize("unparsable", ["models.example.com/v1", "", "https:///v1"])
    def test_rejects_api_mode_with_an_unparsable_url(self, provider, url, unparsable):
        """
        GIVEN one role in api mode with a key and a base URL missing its scheme or host
        WHEN Settings is constructed
        THEN it is refused with the shape the URL must have
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match=r"must be an https:// URL with a host"):
            Settings(
                secret_key="test-secret-key",
                assistant_api_key_ovh=_FAKE_KEY,
                **{provider: "api", url: unparsable},
            )

    @pytest.mark.parametrize(("provider", "url"), _PROVIDER_ROLES)
    def test_local_mode_needs_no_key_and_allows_a_loopback_url(self, provider, url):
        """
        GIVEN one role in local mode with a loopback URL and no key
        WHEN Settings is constructed
        THEN validation passes
        """
        # WHEN
        settings = Settings(
            secret_key="test-secret-key",
            **{provider: "local", url: "http://127.0.0.1:9999/v1"},
        )

        # THEN
        assert getattr(settings, provider) == "local"

    def test_rejects_an_unknown_provider(self):
        """
        GIVEN a provider name that is neither local nor api
        WHEN Settings is constructed
        THEN it is refused, naming the field
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_answer_provider"):
            Settings(secret_key="test-secret-key", assistant_answer_provider="cloud")

    @pytest.mark.parametrize(("raw", "expected"), [("", None), ("   ", None), ("low", "low")])
    def test_reasoning_effort_reads_the_environment(self, monkeypatch, raw, expected):
        """
        GIVEN ASSISTANT_API_REASONING_EFFORT set to an empty, blank or valid value
        WHEN Settings is constructed
        THEN an empty or blank value means None (send nothing) and a valid one is kept
        """
        # GIVEN
        monkeypatch.setenv("ASSISTANT_API_REASONING_EFFORT", raw)

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.assistant_api_reasoning_effort == expected

    def test_reasoning_effort_refuses_a_wrong_case(self, monkeypatch):
        """
        GIVEN ASSISTANT_API_REASONING_EFFORT set to "High"
        WHEN Settings is constructed
        THEN it is refused, naming the field
        """
        # GIVEN
        monkeypatch.setenv("ASSISTANT_API_REASONING_EFFORT", "High")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="assistant_api_reasoning_effort"):
            Settings(secret_key="test-secret-key")


class TestUvicornWorkersSetting:
    """Tests for the worker count the application reads from the container's variable."""

    @pytest.fixture(autouse=True)
    def _isolate_env(self, monkeypatch, tmp_path):
        """Keep a local .env and a worker count of the process out of the tests."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("UVICORN_WORKERS", raising=False)

    def test_defaults_to_one_worker(self):
        """
        GIVEN no UVICORN_WORKERS in the environment
        WHEN Settings is constructed
        THEN the container is taken to run one worker
        """
        # GIVEN/WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.uvicorn_workers == 1

    def test_reads_the_variable_the_container_command_reads(self, monkeypatch):
        """
        GIVEN UVICORN_WORKERS set to 3
        WHEN Settings is constructed
        THEN uvicorn_workers is 3
        """
        # GIVEN
        monkeypatch.setenv("UVICORN_WORKERS", "3")

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.uvicorn_workers == 3

    def test_refuses_a_negative_count(self, monkeypatch):
        """
        GIVEN UVICORN_WORKERS set to -1
        WHEN Settings is constructed
        THEN it is refused, naming the field
        """
        # GIVEN
        monkeypatch.setenv("UVICORN_WORKERS", "-1")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="uvicorn_workers"):
            Settings(secret_key="test-secret-key")

    @pytest.mark.parametrize("raw", ["0", "64"])
    def test_accepts_every_count_uvicorn_runs_with(self, monkeypatch, raw):
        """
        GIVEN UVICORN_WORKERS set to zero (which uvicorn runs as one worker) or to 64
        WHEN Settings is constructed
        THEN the value is accepted as it stands
        """
        # GIVEN
        monkeypatch.setenv("UVICORN_WORKERS", raw)

        # WHEN
        settings = Settings(secret_key="test-secret-key")

        # THEN
        assert settings.uvicorn_workers == int(raw)
