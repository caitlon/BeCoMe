"""Tests for the growth check: it passes a linear reader and fails a quadratic one."""

import gc

import pytest

from tests.shared import timing
from tests.shared.timing import assert_linear_time

_SIZE = 3000


def _text(size: int) -> str:
    return "a" * size


def _linear(text: str) -> None:
    """Spend CPU time in proportion to the length of the text."""
    sum(range(len(text) * 800))


def _quadratic(text: str) -> None:
    """Spend CPU time in proportion to the square of the length of the text."""
    sum(range(len(text) ** 2))


@pytest.fixture
def small_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lower the floor, so the stubs that stand for real work can be a few milliseconds."""
    monkeypatch.setattr(timing, "_FLOOR", 0.0002)


class TestGrowthCheck:
    """A reader whose time per character stays level passes, one whose time grows with it fails."""

    @pytest.mark.usefixtures("small_floor")
    def test_a_linear_reader_passes(self):
        """
        GIVEN a reader that takes time in proportion to the length of its input
        WHEN its growth is checked
        THEN the check passes
        """
        assert_linear_time(_text, _SIZE, _linear)

    @pytest.mark.usefixtures("small_floor")
    def test_a_quadratic_reader_fails_and_the_message_names_both_times_and_lengths(self):
        """
        GIVEN a reader that takes time in proportion to the square of the length of its input
        WHEN its growth is checked
        THEN the check fails, and the message names both times and both lengths
        """
        with pytest.raises(AssertionError, match=r"s on 3000 characters against .* s on 750\b"):
            assert_linear_time(_text, _SIZE, _quadratic)

    def test_a_quadratic_reader_under_the_floor_passes(self):
        """
        GIVEN a quadratic reader whose time on the quarter is far below the floor
        WHEN its growth is checked
        THEN the check passes, because a timer reads noise at that scale
        """
        assert_linear_time(_text, 40, _quadratic)

    @pytest.mark.usefixtures("small_floor")
    def test_the_backstop_fails_a_run_that_is_linear_but_too_long(self, monkeypatch):
        """
        GIVEN a linear reader and a backstop lowered below the time it takes
        WHEN its growth is checked
        THEN the check fails on the backstop, without comparing the two sizes
        """
        monkeypatch.setattr(timing, "_BACKSTOP", 0.0)

        with pytest.raises(AssertionError) as raised:
            assert_linear_time(_text, _SIZE, _linear)

        assert "against" not in str(raised.value)
        assert "characters" in str(raised.value)


class TestCollectorState:
    """The runs are timed with the collector off, and it is left as it was found."""

    def test_the_collector_is_off_during_a_run_and_on_again_after_it(self):
        """
        GIVEN the cyclic collector is on
        WHEN a reader is checked
        THEN the collector is off while the reader runs and on again afterwards
        """
        seen = []

        assert_linear_time(_text, 40, lambda text: seen.append(gc.isenabled()))

        assert seen
        assert not any(seen)
        assert gc.isenabled()

    def test_the_collector_is_on_again_after_a_reader_raises(self):
        """
        GIVEN the cyclic collector is on and a reader that raises
        WHEN it is checked
        THEN the error reaches the caller and the collector is on again
        """

        def raising(text: str) -> None:
            raise ValueError(text)

        with pytest.raises(ValueError, match="aaaaaaaaaa"):
            assert_linear_time(_text, 40, raising)

        assert gc.isenabled()

    def test_a_collector_that_was_off_stays_off(self):
        """
        GIVEN the cyclic collector is off
        WHEN a reader is checked
        THEN the collector is still off afterwards
        """
        gc.disable()
        try:
            assert_linear_time(_text, 40, lambda text: None)

            assert not gc.isenabled()
        finally:
            gc.enable()
