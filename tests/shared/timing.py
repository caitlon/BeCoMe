"""Check that the time a reader takes grows with the size of its input (no network, no database).

A wall-clock bound on one long input fails on a slow shared runner and passes on a quadratic
reader that is fast enough on a fast machine. Growth does not depend on the machine: per
character, a linear reader takes about as long on the full input as on a quarter of it, a
quadratic one about four times as long.

Each run is timed in the CPU time of the calling thread with the cyclic collector off, so that a
pause of the machine, another thread's work or a collection that falls in one run does not read
as growth. The readers are single-threaded, so nothing of theirs is left out.
"""

import gc
import time
from collections.abc import Callable

# The shortest time that counts: below it a timer reads noise, not work.
_FLOOR = 0.005
# The most the time per character may grow from the quarter to the full input: linear gives
# about 1, quadratic about 4.
_MAX_GROWTH = 2
# The longest the full-size run may take, whatever the growth, on any machine.
_BACKSTOP = 30.0


def _timed(run: Callable[[str], object], text: str) -> float:
    """Return the thread CPU time ``run`` takes on ``text``, with the collector off during it.

    The collector is left as it was found: on again if it was on, off if it was off, also when
    ``run`` raises.
    """
    # Start each run on a collected heap, so garbage left by the build or an earlier run does
    # not change what the run costs.
    gc.collect()
    was_enabled = gc.isenabled()
    try:
        gc.disable()
        started = time.thread_time()
        run(text)
        return time.thread_time() - started
    finally:
        if was_enabled:
            gc.enable()
        else:
            gc.disable()


def assert_linear_time(
    build: Callable[[int], str], size: int, run: Callable[[str], object]
) -> None:
    """Fail when ``run`` takes much more time per character on ``size`` than on ``size // 4``.

    The two inputs are timed in turn (quarter, full, quarter, full, ...), three times each, and
    the shortest time of each counts. The comparison is per character of the text ``build``
    returned, not per unit of ``size``, so a builder whose text is not proportional to its size
    is still compared fairly. A quarter time under 5 ms is read as 5 ms. The full run must also
    take at most 30 s, whatever the growth.

    :param build: makes the input from its size (the units are the caller's)
    :param size: the full size, at least 4 so that the quarter is not empty
    :param run: the call to time, given the input
    :raises ValueError: when ``size`` is under 4
    """
    if size < 4:
        raise ValueError(f"size must be at least 4, got {size}")
    quarter_text = build(size // 4)
    full_text = build(size)
    quarter = full = float("inf")
    for _ in range(3):
        quarter = min(quarter, _timed(run, quarter_text))
        full = min(full, _timed(run, full_text))

    assert full <= _BACKSTOP, f"{full:.1f} s on {len(full_text)} characters"
    assert full / len(full_text) <= _MAX_GROWTH * max(quarter, _FLOOR) / len(quarter_text), (
        f"{full:.3f} s on {len(full_text)} characters against {quarter:.3f} s on "
        f"{len(quarter_text)}"
    )
