"""Tests for the growth check.

The tests of the verdict (``TestGrowthLimit``, ``TestFloor``, ``TestBestOfThree``,
``TestInterleaving`` and ``TestBackstop``) script the thread clock so that each rule is pinned
alone: the test hands the check the exact times of its six runs (quarter, full, quarter, full,
quarter, full), and the ``run`` it passes moves the clock on by the time of that run. A reader
that does not run between the two clock reads therefore measures nothing, and the just-over cases
fail. The tests of the verdict on real readers (``TestRealReaders``), of the clock (``TestClock``),
of the collector (``TestCollectorState``) and of the size guard (``TestSizeGuard``) use the real
clock.
"""

import gc
import time
from collections.abc import Callable, Iterator

import pytest

from tests.shared.timing import assert_linear_time

# The full size of the scripted cases: the quarter text has 100 characters, the full one 400.
_SIZE = 400


def _text(size: int) -> str:
    return "a" * size


def _script_clock(
    monkeypatch: pytest.MonkeyPatch, durations: list[float]
) -> tuple[Callable[[str], None], list[int]]:
    """Script the thread clock and return the ``run`` that drives it, with the lengths it saw.

    The clock stands still until ``run`` is called, and each call moves it on by the next
    duration. Only a clock read before a call and one after it can tell the duration, so a read
    that falls outside the call sees no time pass.
    """
    now = 0.0
    pending = iter(durations)
    lengths: list[int] = []

    def run(text: str) -> None:
        nonlocal now
        lengths.append(len(text))
        now += next(pending)

    monkeypatch.setattr(time, "thread_time", lambda: now)
    return run, lengths


def _check(
    monkeypatch: pytest.MonkeyPatch,
    quarter: tuple[float, float, float],
    full: tuple[float, float, float],
    build: Callable[[int], str] = _text,
) -> list[int]:
    """Run the check on scripted times and return the length of the text of each run."""
    run, lengths = _script_clock(
        monkeypatch, [t for pair in zip(quarter, full, strict=True) for t in pair]
    )
    assert_linear_time(build, _SIZE, run)
    return lengths


class TestGrowthLimit:
    """The time per character on the full text may be at most twice that on the quarter."""

    def test_just_under_the_limit_passes(self, monkeypatch):
        """
        GIVEN a full time just under eight times the quarter time on a text four times as long
        WHEN the growth is checked
        THEN the check passes
        """
        _check(monkeypatch, (0.1, 0.1, 0.1), (0.79, 0.79, 0.79))

    def test_exactly_at_the_limit_passes(self, monkeypatch):
        """
        GIVEN a full time exactly eight times the quarter time on a text four times as long
        WHEN the growth is checked
        THEN the check passes, because the limit itself is allowed
        """
        _check(monkeypatch, (0.125, 0.125, 0.125), (1.0, 1.0, 1.0))

    def test_just_over_the_limit_fails_and_the_message_names_times_and_lengths(self, monkeypatch):
        """
        GIVEN a full time just over eight times the quarter time on a text four times as long
        WHEN the growth is checked
        THEN the check fails, and the message names both times and both lengths
        """
        with pytest.raises(
            AssertionError, match=r"^0\.810 s on 400 characters against 0\.100 s on 100$"
        ):
            _check(monkeypatch, (0.1, 0.1, 0.1), (0.81, 0.81, 0.81))

    @pytest.mark.parametrize(
        ("offset", "full", "fails"),
        [
            pytest.param(100, 0.49, False, id="longer-than-size-just-under"),
            pytest.param(100, 0.51, True, id="longer-than-size-just-over"),
            pytest.param(-50, 1.39, False, id="shorter-than-size-just-under"),
            pytest.param(-50, 1.41, True, id="shorter-than-size-just-over"),
        ],
    )
    def test_the_limit_is_per_character_of_the_text_not_per_unit_of_size(
        self, monkeypatch: pytest.MonkeyPatch, offset: int, full: float, fails: bool
    ) -> None:
        """
        GIVEN a builder whose text is not four times as long at the full size as at the quarter
        WHEN the growth is checked
        THEN the verdict follows the lengths of the texts, not the sizes
        """

        def build(size: int) -> str:
            return "a" * (size + offset)

        quarter = (0.1, 0.1, 0.1)

        if fails:
            with pytest.raises(AssertionError, match="against"):
                _check(monkeypatch, quarter, (full, full, full), build)
        else:
            _check(monkeypatch, quarter, (full, full, full), build)


class TestFloor:
    """A quarter time under the floor of 5 ms is read as 5 ms: the full time may be 40 ms."""

    def test_a_quarter_under_the_floor_is_read_as_the_floor(self, monkeypatch):
        """
        GIVEN a quarter time of 1 ms and a full time just under eight times the 5 ms floor
        WHEN the growth is checked
        THEN the check passes
        """
        _check(monkeypatch, (0.001, 0.001, 0.001), (0.039, 0.039, 0.039))

    def test_the_floor_is_no_more_than_five_milliseconds(self, monkeypatch):
        """
        GIVEN a quarter time of 1 ms and a full time just over eight times the 5 ms floor
        WHEN the growth is checked
        THEN the check fails
        """
        with pytest.raises(AssertionError, match="against"):
            _check(monkeypatch, (0.001, 0.001, 0.001), (0.041, 0.041, 0.041))


class TestBestOfThree:
    """The shortest of the three times of each size counts."""

    @pytest.mark.parametrize("fast", [0, 1, 2])
    def test_two_slow_full_runs_do_not_fail_the_check(self, monkeypatch, fast):
        """
        GIVEN three full runs of which one, in any position, is fast and two are far too slow
        WHEN the growth is checked
        THEN the check passes, because the fastest full time counts
        """
        full = [2.0, 2.0, 2.0]
        full[fast] = 0.4

        _check(monkeypatch, (0.1, 0.1, 0.1), (full[0], full[1], full[2]))

    @pytest.mark.parametrize("fast", [0, 1, 2])
    def test_two_slow_quarter_runs_do_not_hide_growth(self, monkeypatch, fast):
        """
        GIVEN three quarter runs of which one, in any position, is fast and two are slow
        WHEN the growth is checked against full runs that grew too much over the fast one
        THEN the check fails, because the fastest quarter time counts
        """
        quarter = [0.3, 0.3, 0.3]
        quarter[fast] = 0.1

        with pytest.raises(AssertionError, match="against"):
            _check(monkeypatch, (quarter[0], quarter[1], quarter[2]), (0.9, 0.9, 0.9))


class TestInterleaving:
    """The two sizes are run in turn, so a slow spell of the machine hits both."""

    def test_the_runs_alternate_between_the_quarter_and_the_full_text(self, monkeypatch):
        """
        GIVEN a check that passes
        WHEN the growth is checked
        THEN the reader saw the quarter and the full text in turn, three times each
        """
        lengths = _check(monkeypatch, (0.1, 0.1, 0.1), (0.4, 0.4, 0.4))

        assert lengths == [100, 400, 100, 400, 100, 400]


class TestBackstop:
    """The full run may take at most 30 s, whatever the growth."""

    def test_a_full_run_just_under_the_backstop_passes(self, monkeypatch):
        """
        GIVEN a full run of 29.9 s with the same time per character as the quarter
        WHEN the growth is checked
        THEN the check passes
        """
        _check(monkeypatch, (7.4, 7.4, 7.4), (29.9, 29.9, 29.9))

    def test_a_full_run_of_exactly_the_backstop_passes(self, monkeypatch):
        """
        GIVEN a full run of exactly 30 s with the same time per character as the quarter
        WHEN the growth is checked
        THEN the check passes, because the backstop itself is allowed
        """
        _check(monkeypatch, (7.5, 7.5, 7.5), (30.0, 30.0, 30.0))

    def test_the_backstop_applies_to_the_fastest_full_run(self, monkeypatch):
        """
        GIVEN full runs of 31 s, 29.9 s and 31 s, with a quarter that keeps the growth in bounds
        WHEN the growth is checked
        THEN the check passes, because the backstop is applied to the fastest full run
        """
        _check(monkeypatch, (7.4, 7.4, 7.4), (31.0, 29.9, 31.0))

    def test_a_fastest_full_run_over_the_backstop_fails_whatever_the_others_take(self, monkeypatch):
        """
        GIVEN full runs of 31 s, 31 s and 30.1 s, with a quarter that keeps the growth in bounds
        WHEN the growth is checked
        THEN the check fails on the backstop, naming the fastest full time
        """
        with pytest.raises(AssertionError, match=r"^30\.1 s on 400 characters$"):
            _check(monkeypatch, (7.5, 7.5, 7.5), (31.0, 31.0, 30.1))

    def test_a_full_run_just_over_the_backstop_fails_without_a_comparison(self, monkeypatch):
        """
        GIVEN a full run of 30.1 s with the same time per character as the quarter
        WHEN the growth is checked
        THEN the check fails on the backstop, naming the time and the length only
        """
        with pytest.raises(AssertionError, match=r"^30\.1 s on 400 characters$"):
            _check(monkeypatch, (7.5, 7.5, 7.5), (30.1, 30.1, 30.1))


class TestSizeGuard:
    """A size under 4 leaves an empty quarter text, and the check refuses it."""

    @pytest.mark.parametrize("size", [-1, 0, 1, 3])
    def test_a_size_under_four_is_refused(self, size):
        """
        GIVEN a size under 4
        WHEN the growth is checked
        THEN the check raises ValueError naming the size, and the reader never runs
        """
        calls: list[str] = []

        with pytest.raises(ValueError, match=rf"at least 4, got {size}$"):
            assert_linear_time(_text, size, calls.append)

        assert calls == []

    def test_the_smallest_size_runs(self):
        """
        GIVEN the size 4
        WHEN the growth is checked
        THEN the reader runs on a text of one character and on one of four
        """
        lengths = []

        assert_linear_time(_text, 4, lambda text: lengths.append(len(text)))

        assert lengths == [1, 4] * 3


def _linear(text: str) -> None:
    sum(range(len(text) * 1000))


def _quadratic(text: str) -> None:
    sum(range(len(text) ** 2))


class TestRealReaders:
    """On the real clock, a linear reader passes and a quadratic one fails."""

    def test_a_linear_reader_passes(self):
        """
        GIVEN a reader whose CPU time grows in proportion to the length of its text
        WHEN its growth is checked on the real clock
        THEN the check passes
        """
        assert_linear_time(_text, 4000, _linear)

    def test_a_quadratic_reader_fails_and_the_message_names_both_times_and_lengths(self):
        """
        GIVEN a reader whose CPU time grows with the square of the length of its text
        WHEN its growth is checked on the real clock
        THEN the check fails, and the message names both times and both lengths
        """
        with pytest.raises(
            AssertionError,
            match=r"^\d+\.\d{3} s on 3600 characters against \d+\.\d{3} s on 900$",
        ):
            assert_linear_time(_text, 3600, _quadratic)


class TestClock:
    """Time spent waiting is not counted: the check reads CPU time of the thread."""

    def test_a_reader_that_waits_longer_per_character_on_longer_text_passes(self):
        """
        GIVEN a reader that sleeps in proportion to the square of the length of its text
        WHEN its growth is checked on the real clock
        THEN the check passes, because the sleep takes no CPU time
        """

        def sleeping(text: str) -> None:
            time.sleep(len(text) ** 2 * 1e-7)

        assert_linear_time(_text, 1000, sleeping)


@pytest.fixture
def collector_state() -> Iterator[None]:
    """Put the cyclic collector back as it was found, whatever a test did to it."""
    was_enabled = gc.isenabled()
    yield
    if was_enabled:
        gc.enable()
    else:
        gc.disable()


@pytest.mark.usefixtures("collector_state")
class TestCollectorState:
    """The runs are timed with the collector off, and it is left as it was found."""

    def test_the_collector_is_off_during_a_run_and_on_again_after_it(self):
        """
        GIVEN the cyclic collector is on
        WHEN a reader is checked
        THEN the collector is off while the reader runs and on again afterwards
        """
        gc.enable()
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
        gc.enable()

        def raising(text: str) -> None:
            raise ValueError(text)

        with pytest.raises(ValueError, match="aaaaaaaaaa"):
            assert_linear_time(_text, 40, raising)

        assert gc.isenabled()

    def test_a_collector_that_was_off_stays_off(self):
        """
        GIVEN the cyclic collector is off
        WHEN a reader is checked
        THEN the collector is off during the run and still off afterwards
        """
        gc.disable()
        seen = []

        assert_linear_time(_text, 40, lambda text: seen.append(gc.isenabled()))

        assert seen
        assert not any(seen)
        assert not gc.isenabled()

    def test_a_collector_that_a_reader_turns_on_is_off_again_when_it_was_off_before(self):
        """
        GIVEN the cyclic collector is off and a reader that turns it on
        WHEN it is checked
        THEN the collector is off again afterwards
        """
        gc.disable()

        assert_linear_time(_text, 40, lambda text: gc.enable())

        assert not gc.isenabled()

    def test_a_collector_that_was_off_stays_off_after_a_reader_raises(self):
        """
        GIVEN the cyclic collector is off and a reader that raises
        WHEN it is checked
        THEN the error reaches the caller and the collector is still off
        """
        gc.disable()

        def raising(text: str) -> None:
            raise ValueError(text)

        with pytest.raises(ValueError, match="aaaaaaaaaa"):
            assert_linear_time(_text, 40, raising)

        assert not gc.isenabled()

    def test_the_heap_is_collected_in_full_before_each_run(self, monkeypatch):
        """
        GIVEN the cyclic collector is off, so that no automatic collection can interleave
        WHEN a reader is checked, and every collection, clock read and run is recorded in order
        THEN a full (generation 2) collection starts before each of the six runs, outside the
            two clock reads that time it
        """
        gc.disable()
        events: list[tuple[str, int | None]] = []
        real_clock = time.thread_time

        def clock() -> float:
            events.append(("clock", None))
            return real_clock()

        monkeypatch.setattr(time, "thread_time", clock)

        def on_collection(phase: str, info: dict[str, int]) -> None:
            if phase == "start":
                events.append(("start", info["generation"]))

        def run(text: str) -> None:
            events.append(("run", None))

        gc.callbacks.append(on_collection)
        try:
            assert_linear_time(_text, 40, run)
        finally:
            gc.callbacks.remove(on_collection)

        assert events == [("start", 2), ("clock", None), ("run", None), ("clock", None)] * 6
