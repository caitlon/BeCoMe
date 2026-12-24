"""Tests for the growth check.

The tests of the verdict (``TestGrowthLimit``, ``TestFloor``, ``TestBestOfThree``,
``TestExtraRounds``, ``TestInterleaving`` and ``TestBackstop``) script the thread clock so that
each rule is pinned alone: the test hands the check the exact times of its short runs and of its
full runs, and the ``run`` it passes moves the clock on by the next time of that size. A reader
that does not run between the two clock reads therefore measures nothing, and the just-over cases
fail. The tests of the verdict on real readers (``TestRealReaders``), of the clock (``TestClock``),
of the collector (``TestCollectorState``) and of the size guard (``TestSizeGuard``) use the real
clock.
"""

import gc
import re
import time
from collections.abc import Callable, Iterator, Sequence

import pytest

from tests.shared.timing import assert_linear_time

# The full size of the scripted cases: the short text has 100 characters, the full one 1600.
_SIZE = 1600
# More times of each size than any check asks for: twelve rounds and two short runs more.
_MOST_RUNS = 14


def _text(size: int) -> str:
    return "a" * size


def _script_clock(
    monkeypatch: pytest.MonkeyPatch, short: Sequence[float], full: Sequence[float]
) -> tuple[Callable[[str], None], list[int]]:
    """Script the thread clock and return the ``run`` that drives it, with the lengths it saw.

    The clock stands still until ``run`` is called, and each call moves it on by the next time of
    the size of its text. Only a clock read before a call and one after it can tell the duration,
    so a read that falls outside the call sees no time pass.
    """
    now = 0.0
    pending = {False: iter(short), True: iter(full)}
    lengths: list[int] = []

    def run(text: str) -> None:
        nonlocal now
        lengths.append(len(text))
        now += next(pending[len(text) > _SIZE // 2])

    monkeypatch.setattr(time, "thread_time", lambda: now)
    return run, lengths


def _check(
    monkeypatch: pytest.MonkeyPatch,
    short: Sequence[float],
    full: Sequence[float],
    build: Callable[[int], str] = _text,
    lengths: list[int] | None = None,
) -> list[int]:
    """Run the check on scripted times and return the length of the text of each run.

    The last time of each size repeats as often as a check can ask for it. ``lengths`` receives
    the same lengths, for a caller whose check raises.
    """
    run, seen = _script_clock(
        monkeypatch, *([*times, *[times[-1]] * _MOST_RUNS] for times in (short, full))
    )
    try:
        assert_linear_time(build, _SIZE, run)
    finally:
        if lengths is not None:
            lengths.extend(seen)
    return seen


class TestGrowthLimit:
    """The time per character on the full text may be at most four times that on the short one."""

    def test_just_under_the_limit_passes(self, monkeypatch):
        """
        GIVEN a full time just under 64 times the short time on a text sixteen times as long
        WHEN the growth is checked
        THEN the check passes
        """
        _check(monkeypatch, [0.01], [0.63])

    def test_exactly_at_the_limit_passes(self, monkeypatch):
        """
        GIVEN a full time exactly 64 times the short time on a text sixteen times as long
        WHEN the growth is checked
        THEN the check passes, because the limit itself is allowed
        """
        _check(monkeypatch, [0.015625], [1.0])

    def test_just_over_the_limit_fails_and_the_message_names_times_and_lengths(self, monkeypatch):
        """
        GIVEN a full time just over 64 times the short time on a text sixteen times as long
        WHEN the growth is checked
        THEN the check fails, and the message names both times and both lengths
        """
        with pytest.raises(
            AssertionError, match=r"^0\.650 s on 1600 characters against 0\.0100 s on 100$"
        ):
            _check(monkeypatch, [0.01], [0.65])

    @pytest.mark.parametrize(
        ("offset", "full", "fails"),
        [
            pytest.param(100, 0.33, False, id="longer-than-size-just-under"),
            pytest.param(100, 0.35, True, id="longer-than-size-just-over"),
            pytest.param(-50, 1.23, False, id="shorter-than-size-just-under"),
            pytest.param(-50, 1.25, True, id="shorter-than-size-just-over"),
        ],
    )
    def test_the_limit_is_per_character_of_the_text_not_per_unit_of_size(
        self, monkeypatch: pytest.MonkeyPatch, offset: int, full: float, fails: bool
    ) -> None:
        """
        GIVEN a builder whose text is not sixteen times as long at the full size as at the short
        WHEN the growth is checked
        THEN the verdict follows the lengths of the texts, not the sizes
        """

        def build(size: int) -> str:
            return "a" * (size + offset)

        if fails:
            with pytest.raises(AssertionError, match="against"):
                _check(monkeypatch, [0.01], [full], build)
        else:
            _check(monkeypatch, [0.01], [full], build)


class TestFloor:
    """A short time under the floor of 0.625 ms is read as that: the full time may be 40 ms."""

    def test_a_short_time_under_the_floor_is_read_as_the_floor(self, monkeypatch):
        """
        GIVEN a short time of 0.1 ms and a full time just under 64 times the floor
        WHEN the growth is checked
        THEN the check passes
        """
        _check(monkeypatch, [0.0001], [0.039])

    def test_the_floor_lets_no_more_than_forty_milliseconds_pass(self, monkeypatch):
        """
        GIVEN a short time of 0.1 ms and a full time just over 64 times the floor
        WHEN the growth is checked
        THEN the check fails
        """
        with pytest.raises(AssertionError, match="against"):
            _check(monkeypatch, [0.0001], [0.041])


class TestBestOfThree:
    """The shortest time of each size counts, and there are at least three short ones."""

    @pytest.mark.parametrize(
        ("fast", "expected"),
        [
            pytest.param(0, [100, 1600, 100, 100], id="first"),
            pytest.param(1, [100, 1600, 100, 1600, 100], id="second"),
            pytest.param(2, [100, 1600, 100, 1600, 100, 1600], id="third"),
        ],
    )
    def test_slow_full_runs_do_not_fail_the_check(self, monkeypatch, fast, expected):
        """
        GIVEN full runs that are far too slow until the first, second or third one
        WHEN the growth is checked
        THEN the check passes with that full run and three short ones, because the fastest full
            time counts
        """
        full = [2.0] * fast + [0.16, 2.0]

        assert _check(monkeypatch, [0.01], full) == expected

    @pytest.mark.parametrize("fast", [0, 1, 2])
    def test_two_slow_short_runs_do_not_hide_growth(self, monkeypatch, fast):
        """
        GIVEN three short runs of which one, in any position, is fast and two are slow, and slow
            ones in every later round
        WHEN the growth is checked against full runs that grew too much over the fast one
        THEN the check fails, because the fastest short time counts
        """
        short = [0.03, 0.03, 0.03, 0.03]
        short[fast] = 0.01

        with pytest.raises(AssertionError, match="against"):
            _check(monkeypatch, short, [0.9])


class TestExtraRounds:
    """Further rounds run only while the growth is over the limit, up to twelve or 10 s."""

    @pytest.mark.parametrize("fast", [4, 8, 12])
    def test_the_check_goes_on_until_a_full_run_is_fast_enough(self, monkeypatch, fast):
        """
        GIVEN full runs that are too slow until round 4, 8 or 12
        WHEN the growth is checked
        THEN the check passes in that round and runs no further one
        """
        assert len(_check(monkeypatch, [0.01], [0.8] * (fast - 1) + [0.16])) == 2 * fast

    def test_growth_in_every_round_fails_after_twelve(self, monkeypatch):
        """
        GIVEN full runs that grew too much in every round
        WHEN the growth is checked
        THEN the check fails, after twelve rounds
        """
        lengths: list[int] = []

        with pytest.raises(AssertionError, match="against"):
            _check(monkeypatch, [0.01], [0.65], lengths=lengths)

        assert lengths == [100, 1600] * 12

    @pytest.mark.parametrize(
        ("full", "rounds"),
        [
            pytest.param(6.0, 3, id="over-in-the-second"),
            pytest.param(2.4, 5, id="over-in-the-fifth"),
            pytest.param(0.93, 11, id="over-in-the-eleventh"),
        ],
    )
    def test_no_further_round_starts_once_the_runs_have_taken_ten_seconds(
        self, monkeypatch, full, rounds
    ):
        """
        GIVEN growth over the limit in every round, and rounds that pass 10 s together in the
            second, the fifth or the eleventh
        WHEN the growth is checked
        THEN the check fails after that round, but not before the third
        """
        lengths: list[int] = []

        with pytest.raises(AssertionError, match="against"):
            _check(monkeypatch, [0.01], [full], lengths=lengths)

        assert len(lengths) == 2 * rounds

    def test_the_short_runs_count_towards_the_ten_seconds(self, monkeypatch):
        """
        GIVEN growth over the limit in every round, and full runs that take under 10 s in nine
            rounds, but over 10 s together with the short ones
        WHEN the growth is checked
        THEN the check fails after nine rounds
        """
        lengths: list[int] = []

        with pytest.raises(AssertionError, match="against"):
            _check(monkeypatch, [0.016], [1.1], lengths=lengths)

        assert len(lengths) == 2 * 9

    def test_a_slow_short_run_in_a_later_round_does_not_end_the_check(self, monkeypatch):
        """
        GIVEN growth over the limit in the first three rounds, and short runs from the fourth on
            so slow that a comparison within one round would pass
        WHEN the growth is checked
        THEN the check fails, because the fastest time of all rounds counts
        """
        with pytest.raises(AssertionError, match="against"):
            _check(monkeypatch, [0.01, 0.01, 0.01, 0.05], [0.9])


class TestInterleaving:
    """Short runs stand on both sides of a full one, so a slow spell of the machine hits both."""

    def test_the_full_text_is_read_once_between_three_short_runs(self, monkeypatch):
        """
        GIVEN a check whose first full run is within the limit
        WHEN the growth is checked
        THEN the reader saw the full text once, after one short run and before two more
        """
        lengths = _check(monkeypatch, [0.01], [0.16])

        assert lengths == [100, 1600, 100, 100]

    def test_growth_that_a_later_short_run_shows_starts_further_rounds(self, monkeypatch):
        """
        GIVEN a slow first short run that hides the growth, and fast ones after it
        WHEN the growth is checked
        THEN the check goes on in rounds of a short and a full run, and fails after twelve
        """
        lengths: list[int] = []

        with pytest.raises(AssertionError, match="against"):
            _check(monkeypatch, [0.03, 0.01], [0.7], lengths=lengths)

        assert lengths == [100, 1600, 100] + [100, 1600] * 11


class TestBackstop:
    """The full run may take at most 30 s, whatever the growth."""

    def test_a_full_run_just_under_the_backstop_passes(self, monkeypatch):
        """
        GIVEN a full run of 29.9 s with the same time per character as the short one
        WHEN the growth is checked
        THEN the check passes
        """
        _check(monkeypatch, [1.87], [29.9])

    def test_a_full_run_of_exactly_the_backstop_passes(self, monkeypatch):
        """
        GIVEN a full run of exactly 30 s with the same time per character as the short one
        WHEN the growth is checked
        THEN the check passes, because the backstop itself is allowed
        """
        _check(monkeypatch, [1.875], [30.0])

    def test_the_backstop_applies_to_the_fastest_full_run(self, monkeypatch):
        """
        GIVEN full runs of 31 s, 29.9 s and 31 s, with a short time that keeps the growth in
            bounds
        WHEN the growth is checked
        THEN the check passes, because the backstop is applied to the fastest full run
        """
        _check(monkeypatch, [1.87], [31.0, 29.9, 31.0])

    def test_a_fastest_full_run_over_the_backstop_fails_whatever_the_others_take(self, monkeypatch):
        """
        GIVEN full runs of 31 s, 31 s and 30.1 s, with a short time that keeps the growth in
            bounds
        WHEN the growth is checked
        THEN the check fails on the backstop, naming the fastest full time
        """
        with pytest.raises(AssertionError, match=r"^30\.1 s on 1600 characters$"):
            _check(monkeypatch, [1.875], [31.0, 31.0, 30.1])

    def test_a_full_run_over_the_backstop_fails_after_three_rounds_without_a_comparison(
        self, monkeypatch
    ):
        """
        GIVEN full runs of 30.1 s whose growth is over the limit too
        WHEN the growth is checked
        THEN the check fails on the backstop after three rounds, naming the time and the length
            only
        """
        lengths: list[int] = []

        with pytest.raises(AssertionError, match=r"^30\.1 s on 1600 characters$"):
            _check(monkeypatch, [0.1], [30.1], lengths=lengths)

        assert lengths == [100, 1600] * 3


class TestSizeGuard:
    """A size under 16 leaves an empty short text, and the check refuses it."""

    @pytest.mark.parametrize("size", [-1, 0, 1, 15])
    def test_a_size_under_sixteen_is_refused(self, size):
        """
        GIVEN a size under 16
        WHEN the growth is checked
        THEN the check raises ValueError naming the size, and the reader never runs
        """
        calls: list[str] = []

        with pytest.raises(ValueError, match=rf"at least 16, got {size}$"):
            assert_linear_time(_text, size, calls.append)

        assert calls == []

    def test_the_smallest_size_runs(self):
        """
        GIVEN the size 16
        WHEN the growth is checked
        THEN the reader runs on a text of one character and on one of sixteen
        """
        lengths = []

        assert_linear_time(_text, 16, lambda text: lengths.append(len(text)))

        assert lengths == [1, 16, 1, 1]


def _linear(text: str) -> None:
    sum(range(len(text) * 1000))


def _quadratic(text: str) -> None:
    sum(range(len(text) ** 2))


def _quadratic_in_the_regex_engine(text: str) -> None:
    # On a text without a "b", the search tries every start and reads the rest from each.
    re.search("a*b", text)


class TestRealReaders:
    """On the real clock, a linear reader passes and a quadratic one fails."""

    def test_a_linear_reader_passes(self):
        """
        GIVEN a reader whose CPU time grows in proportion to the length of its text
        WHEN its growth is checked on the real clock
        THEN the check passes
        """
        assert_linear_time(_text, 4000, _linear)

    @pytest.mark.parametrize(
        ("run", "size", "short_size"),
        [
            pytest.param(_quadratic, 4800, 300, id="in-python"),
            pytest.param(_quadratic_in_the_regex_engine, 20_000, 1250, id="in-the-regex-engine"),
        ],
    )
    def test_a_quadratic_reader_fails_and_the_message_names_both_times_and_lengths(
        self, run, size, short_size
    ):
        """
        GIVEN a reader whose CPU time grows with the square of the length of its text, in Python
            code or inside one call of the regular expression engine
        WHEN its growth is checked on the real clock
        THEN the check fails, and the message names both times and both lengths
        """
        with pytest.raises(
            AssertionError,
            match=rf"^\d+\.\d{{3}} s on {size} characters against "
            rf"\d+\.\d{{4}} s on {short_size}$",
        ):
            assert_linear_time(_text, size, run)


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

        with pytest.raises(ValueError, match=r"^a{10}$"):
            assert_linear_time(_text, 160, raising)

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

        with pytest.raises(ValueError, match=r"^a{10}$"):
            assert_linear_time(_text, 160, raising)

        assert not gc.isenabled()

    def test_the_heap_is_collected_in_full_before_each_run(self, monkeypatch):
        """
        GIVEN the cyclic collector is off, so that no automatic collection can interleave
        WHEN a reader is checked, and every collection, clock read and run is recorded in order
        THEN a full (generation 2) collection starts once before the check, and once before each
            of the four runs, outside the two clock reads that time it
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

        timed_run = [("start", 2), ("clock", None), ("run", None), ("clock", None)]
        assert events == [("start", 2), *timed_run * 4]

    def test_the_heap_is_collected_before_it_is_frozen(self, monkeypatch):
        """
        GIVEN a collector that records its calls instead of running
        WHEN a reader is checked
        THEN the first two calls collect and then freeze, or garbage would stay for the process
        """
        calls: list[str] = []
        monkeypatch.setattr(gc, "collect", lambda: calls.append("collect"))
        monkeypatch.setattr(gc, "freeze", lambda: calls.append("freeze"))

        assert_linear_time(_text, 40, len)

        assert calls == ["collect", "freeze", *["collect"] * 4]

    def test_what_was_there_before_the_check_is_not_walked_before_each_run(self):
        """
        GIVEN an object the collector tracks
        WHEN a reader is checked, and each run lists the objects a collection would walk
        THEN the object is not among them, in any run
        """
        there_before: list[object] = [[]]
        walked = []

        def run(text: str) -> None:
            walked.append(any(tracked is there_before for tracked in gc.get_objects()))

        assert_linear_time(_text, 40, run)

        assert walked == [False] * 4
