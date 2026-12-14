"""Check that the time a reader takes grows with the size of its input (no network, no database).

A wall-clock bound on one long input fails on a slow shared runner and passes on a quadratic
reader that is fast enough on a fast machine. Growth does not depend on the machine: per
character, a linear reader takes about as long on the full input as on a quarter of it, a
quadratic one about four times as long.

Each run is timed in process time with the cyclic collector off, so that a pause of the machine
or a collection that falls in one run does not read as growth.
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
    """Return the process time ``run`` takes on ``text``, with the collector off during it."""
    gc.collect()
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        started = time.process_time()
        run(text)
        return time.process_time() - started
    finally:
        if was_enabled:
            gc.enable()


def assert_linear_time(
    build: Callable[[int], str], size: int, run: Callable[[str], object]
) -> None:
    """Fail when ``run`` takes much more time per character on ``size`` than on ``size // 4``.

    The two inputs are timed in turn, three times each, and the shortest time of each counts.

    :param build: makes the input from its size (the units are the caller's)
    :param size: the full size
    :param run: the call to time, given the input
    """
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
