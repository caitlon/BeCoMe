"""The heap pytest built while collecting stays out of the garbage collections of the run."""

import gc
import weakref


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
