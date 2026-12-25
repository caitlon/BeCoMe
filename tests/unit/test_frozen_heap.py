"""The heap pytest built while collecting stays out of the garbage collections of the run."""

import gc

from tests import conftest


def test_pytest_calls_the_hook_when_the_collection_ends(pytestconfig):
    """
    GIVEN the plugins of this run
    WHEN pytest looks up who waits for the end of the collection
    THEN the hook that freezes the heap is among them
    """
    hooks = pytestconfig.pluginmanager.hook.pytest_collection_finish.get_hookimpls()

    assert conftest.pytest_collection_finish in [hook.function for hook in hooks]


def test_garbage_of_the_collection_is_freed_before_the_heap_is_frozen(monkeypatch):
    """
    GIVEN a collector that records its calls instead of running
    WHEN pytest reports that the tests are collected
    THEN the heap is collected first and frozen after it, or the garbage would stay for the run
    """
    calls: list[str] = []
    monkeypatch.setattr(gc, "collect", lambda: calls.append("collect"))
    monkeypatch.setattr(gc, "freeze", lambda: calls.append("freeze"))

    conftest.pytest_collection_finish()

    assert calls == ["collect", "freeze"]
