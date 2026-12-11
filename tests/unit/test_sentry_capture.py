"""Tests for the Sentry capture helper: it leaves the SDK as it found it."""

from collections.abc import Iterator
from typing import Any

import pytest
import sentry_sdk
import sentry_sdk.integrations as sentry_integrations
from sentry_sdk.transport import Transport

from tests.shared.sentry_capture import FAKE_DSN, app_sentry, capturing_transport

_DISABLED = ("redis", "langchain", "langgraph", "openai")


def _registries() -> tuple[set[str], set[str]]:
    return (
        sentry_integrations._processed_integrations,
        sentry_integrations._installed_integrations,
    )


def _disabled_state() -> list[set[str]]:
    return [{name for name in _DISABLED if name in registry} for registry in _registries()]


def _set_registries(processed: set[str], installed: set[str]) -> None:
    """Set the entries of the four disabled integrations, leaving every other entry alone."""
    for registry, names in zip(_registries(), (processed, installed), strict=True):
        registry.difference_update(_DISABLED)
        registry.update(names)


class _Silent(Transport):
    def capture_envelope(self, envelope: Any) -> None:
        pass


def _bind_client_without_integrations() -> None:
    """Bind a client that sets nothing up; a scope keeps no breadcrumb without a client."""
    sentry_sdk.get_global_scope().set_client(
        sentry_sdk.Client(
            dsn=FAKE_DSN,
            transport=_Silent(),
            default_integrations=False,
            auto_enabling_integrations=False,
        )
    )


def _scopes() -> tuple[object, object, object]:
    return (
        sentry_sdk.get_global_scope(),
        sentry_sdk.get_isolation_scope(),
        sentry_sdk.get_current_scope(),
    )


@pytest.fixture(autouse=True)
def _keep_sdk_state() -> Iterator[None]:
    """Give the entries of the four disabled integrations and the global client back.

    Entries of the other integrations stay: their patches cannot be undone, and forgetting
    them would make a later ``init`` patch twice.
    """
    registries = _registries()
    saved = _disabled_state()
    client = sentry_sdk.get_global_scope().client
    yield
    for registry, names in zip(registries, saved, strict=True):
        registry.difference_update(_DISABLED)
        registry.update(names)
    sentry_sdk.get_global_scope().set_client(client)


class TestCapturingTransport:
    """The context manager leaves scopes, client and registries as it found them."""

    def test_scope_data_set_before_is_hidden_inside_and_back_afterwards(self):
        """GIVEN data on both scopes; WHEN inside the helper; THEN it is hidden, then back."""
        # GIVEN: a bound client, because a scope keeps no breadcrumb without one
        _bind_client_without_integrations()
        isolation = sentry_sdk.get_isolation_scope()
        current = sentry_sdk.get_current_scope()
        isolation.set_tag("before_isolation", "yes")
        current.set_tag("before_current", "yes")
        isolation.add_breadcrumb(message="before_isolation")
        current.add_breadcrumb(message="before_current")
        try:
            # WHEN
            with capturing_transport():
                inner_isolation = sentry_sdk.get_isolation_scope()
                inner_current = sentry_sdk.get_current_scope()

                # THEN
                assert "before_isolation" not in inner_isolation._tags
                assert "before_current" not in inner_current._tags
                assert not list(inner_isolation._breadcrumbs)
                assert not list(inner_current._breadcrumbs)
            assert isolation._tags["before_isolation"] == "yes"
            assert current._tags["before_current"] == "yes"
            assert [c["message"] for c in isolation._breadcrumbs] == ["before_isolation"]
            assert [c["message"] for c in current._breadcrumbs] == ["before_current"]
        finally:
            isolation.clear()
            current.clear()

    def test_scopes_and_scope_data_are_the_same_afterwards(self):
        """GIVEN scopes before; WHEN a tag and a breadcrumb are set inside; THEN none leaks."""
        # GIVEN
        _bind_client_without_integrations()
        before = _scopes()
        tags_before = dict(sentry_sdk.get_isolation_scope()._tags)
        crumbs_before = list(sentry_sdk.get_isolation_scope()._breadcrumbs)

        # WHEN
        with capturing_transport():
            sentry_sdk.set_tag("leak", "yes")
            sentry_sdk.add_breadcrumb(message="leak")
            sentry_sdk.get_current_scope().set_tag("leak_current", "yes")

        # THEN
        after = _scopes()
        assert all(a is b for a, b in zip(before, after, strict=True))
        assert dict(sentry_sdk.get_isolation_scope()._tags) == tags_before
        assert list(sentry_sdk.get_isolation_scope()._breadcrumbs) == crumbs_before
        assert "leak_current" not in sentry_sdk.get_current_scope()._tags

    def test_a_client_bound_before_comes_back(self):
        """GIVEN a bound client; WHEN another is bound inside; THEN the first returns."""
        # GIVEN
        client = sentry_sdk.Client(
            dsn=FAKE_DSN,
            transport=_Silent(),
            default_integrations=False,
            auto_enabling_integrations=False,
        )
        sentry_sdk.get_global_scope().set_client(client)

        # WHEN
        with capturing_transport():
            sentry_sdk.get_global_scope().set_client(None)

        # THEN
        assert sentry_sdk.get_global_scope().client is client

    def test_registry_entries_equal_their_state_before_when_present(self):
        """GIVEN the four entries present; WHEN used; THEN they are present afterwards."""
        # GIVEN
        _set_registries(set(_DISABLED), set(_DISABLED))

        # WHEN
        with capturing_transport():
            assert _disabled_state() == [set(), set()]

        # THEN
        assert _disabled_state() == [set(_DISABLED), set(_DISABLED)]

    def test_registry_entries_equal_their_state_before_when_absent(self):
        """GIVEN the four entries absent; WHEN one is added inside; THEN none remains."""
        # GIVEN
        _set_registries(set(), set())

        # WHEN
        with capturing_transport():
            for registry in _registries():
                registry.add("redis")

        # THEN
        assert _disabled_state() == [set(), set()]

    def test_each_registry_is_restored_to_its_own_state(self):
        """GIVEN redis only in the processed registry; WHEN used; THEN the same afterwards."""
        # GIVEN
        _set_registries({"redis"}, set())

        # WHEN
        with capturing_transport():
            pass

        # THEN
        assert _disabled_state() == [{"redis"}, set()]


class TestAppSentry:
    """The application's own set-up runs on the capturing transport, and is undone."""

    def test_scopes_client_and_registries_are_restored(self):
        """GIVEN state before; WHEN app_sentry exits; THEN client, scopes and entries match."""
        # GIVEN
        before_scopes = _scopes()
        before_client = sentry_sdk.get_global_scope().client
        before_registries = _disabled_state()

        # WHEN
        with app_sentry():
            assert sentry_sdk.get_global_scope().client is not before_client
            sentry_sdk.set_tag("leak", "yes")

        # THEN
        assert all(a is b for a, b in zip(before_scopes, _scopes(), strict=True))
        assert sentry_sdk.get_global_scope().client is before_client
        assert "leak" not in sentry_sdk.get_isolation_scope()._tags
        assert _disabled_state() == before_registries

    def test_an_integration_set_up_earlier_is_still_disabled(self):
        """GIVEN the four set up by an earlier init; WHEN used; THEN disabled, entries kept."""
        # GIVEN
        _set_registries(set(_DISABLED), set(_DISABLED))

        # WHEN
        with app_sentry():
            integrations = sentry_sdk.get_client().integrations

            # THEN
            assert not set(_DISABLED) & set(integrations)
        assert _disabled_state() == [set(_DISABLED), set(_DISABLED)]

    def test_a_transport_from_the_application_init_is_refused(self, monkeypatch):
        """GIVEN an init that passes its own transport; WHEN app_sentry runs; THEN TypeError."""

        # GIVEN
        def init_with_own_transport(settings: Any) -> None:
            sentry_sdk.init(dsn=settings.sentry_dsn, transport=_Silent())

        monkeypatch.setattr("api.main._init_sentry", init_with_own_transport)

        # WHEN / THEN
        with pytest.raises(TypeError, match="transport"), app_sentry():
            pass
