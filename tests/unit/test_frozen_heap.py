"""The heap pytest built while collecting stays out of the garbage collections of the run."""

import gc
import weakref

from tests import conftest


class _Node:
    """A class of a test module, so it exists before the first test runs."""

    def __init__(self) -> None:
        self.itself = self


def test_what_the_collection_built_is_not_walked_again():
    """
    GIVEN a class that pytest imported while it collected the tests
    WHEN the objects a garbage collection walks are listed
    THEN the class is not among them
    """
    assert not any(tracked is _Node for tracked in gc.get_objects())


def test_what_a_test_builds_is_still_collected():
    """
    GIVEN a reference cycle that a test made and dropped
    WHEN the heap is collected
    THEN the cycle is freed
    """
    dropped = weakref.ref(_Node())

    gc.collect()

    assert dropped() is None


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
