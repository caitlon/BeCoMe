"""Check that the time a reader takes grows with the size of its input (no network, no database).

A wall-clock bound on one long input fails on a slow shared runner and passes on a quadratic
reader that is fast enough on a fast machine. Growth does not depend on the machine: the same
reader takes about four times as long on four times the input if it is linear, about sixteen
times as long if it is quadratic.
"""

import time
from collections.abc import Callable

_RUNS = 3
# The shortest time that counts: below it a timer reads noise, not work.
_FLOOR = 0.005
# Linear growth gives about 4 for four times the input, quadratic about 16.
_MAX_RATIO = 8
# The longest the full-size run may take, whatever the ratio, on any machine.
_BACKSTOP = 30.0


def _best_of_three(run: Callable[[str], object], text: str) -> float:
    """Return the shortest of three timed runs of ``run`` on ``text``."""
    best = float("inf")
    for _ in range(_RUNS):
        started = time.perf_counter()
        run(text)
        best = min(best, time.perf_counter() - started)
    return best


def assert_linear_time(
    build: Callable[[int], str], size: int, run: Callable[[str], object]
) -> None:
    """Fail when ``run`` takes much more than four times as long on ``size`` as on ``size // 4``.

    :param build: makes the input from its size (the units are the caller's)
    :param size: the full size
    :param run: the call to time, given the input
    """
    quarter = _best_of_three(run, build(size // 4))
    full = _best_of_three(run, build(size))

    assert full <= _BACKSTOP, f"{full:.1f} s on {size} units"
    assert full <= _MAX_RATIO * max(quarter, _FLOOR), (
        f"{full:.3f} s on {size} units against {quarter:.3f} s on {size // 4}"
    )
