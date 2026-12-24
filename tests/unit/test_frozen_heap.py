"""The heap pytest built while collecting stays out of the garbage collections of the run."""

import gc

from tests import conftest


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
