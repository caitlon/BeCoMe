"""Check that the time a reader takes grows with the size of its input (no network, no database).

A wall-clock bound on one long input fails on a slow shared runner and passes on a quadratic
reader that is fast enough on a fast machine. Growth depends far less on the machine: per
character, a linear reader takes about as long on the full input as on a sixteenth of it, a
quadratic one about sixteen times as long.

A busy machine still moves the ratio of a linear reader. When other processes fill the shared
caches, a reader whose data no longer fits takes two to three and a half times as long per
character on the full input, while the short input stays in the cache and keeps its speed. The
sizes are therefore far enough apart for the limit to stand above that and well below sixteen. The
price is that a reader with a quadratic part passes while that part takes under four fifths of the
full run.

Each run is timed in the CPU time of the calling thread with the cyclic collector off, so that a
pause of the machine, another thread's work or a collection that falls in one run does not read
as growth. The readers are single-threaded, so nothing of theirs is left out.

Noise only ever adds time, so the two sizes need different care. A full run under the limit is
final: without the noise it would be further under. A slow short run is what can hide growth, so
the shortest of at least three counts, and they stand on both sides of the full run, where a slow
spell of the machine that covers all of them covers the full run too.
"""

import gc
import time
from collections.abc import Callable

# How many times shorter the short input is than the full one.
_RATIO = 16
# The most the time per character may grow from the short to the full input: linear gives about
# 1, or up to about 3.5 on contended caches, and quadratic about 16.
_MAX_GROWTH = 4
# The shortest time of the short run that counts. On a text sixteen times as long, a full run
# under 40 ms (this times the ratio and the limit) therefore passes whatever its growth.
_FLOOR = 0.000625
# The fewest short runs behind a verdict, and the fewest rounds before a check fails.
_ROUNDS = 3
# The most rounds a check runs while the growth is over the limit.
_MAX_ROUNDS = 12
# The seconds of timed runs after which no further round starts, so that a slow reader that really
# grows too much fails before the time limit of a CI job.
_ROUNDS_BUDGET = 10.0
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
    """Fail when ``run`` takes much more time per character on ``size`` than on ``size // 16``.

    A round times the short input and then the full one. When the full run is within the limit, the
    short input is timed again until it has three times, and the check passes if the growth over
    the shortest of them is still within the limit. While it is over, further rounds follow, up to
    twelve in all or until the runs have taken 10 s, and the shortest time of each size counts:
    more rounds bring both times closer to the true ones, and a reader that really grows too much
    fails after any number of them. The comparison is per character of the text ``build``
    returned, not per unit of ``size``, so a builder whose text is not proportional to its size is
    still compared fairly. A short time under 0.625 ms is read as 0.625 ms. The full run must also
    take at most 30 s, whatever the growth.

    The heap is frozen first and stays so, because late in a run it holds much that was made after
    the tests were collected. The collection before each run then walks only what the runs left.

    :param build: makes the input from its size (the units are the caller's)
    :param size: the full size, at least 16 so that the short input is not empty
    :param run: the call to time, given the input
    :raises ValueError: when ``size`` is under 16
    """
    if size < _RATIO:
        raise ValueError(f"size must be at least {_RATIO}, got {size}")
    gc.collect()
    gc.freeze()
    short_text = build(size // _RATIO)
    full_text = build(size)
    shorts: list[float] = []
    fulls: list[float] = []

    def within_limits() -> bool:
        limit = _MAX_GROWTH * max(min(shorts), _FLOOR) / len(short_text)
        return min(fulls) <= _BACKSTOP and min(fulls) / len(full_text) <= limit

    for done in range(1, _MAX_ROUNDS + 1):
        shorts.append(_timed(run, short_text))
        fulls.append(_timed(run, full_text))
        while within_limits():
            if len(shorts) >= _ROUNDS:
                return
            shorts.append(_timed(run, short_text))
        if done < _ROUNDS:
            continue
        assert min(fulls) <= _BACKSTOP, f"{min(fulls):.1f} s on {len(full_text)} characters"
        if sum(shorts) + sum(fulls) >= _ROUNDS_BUDGET:
            break

    raise AssertionError(
        f"{min(fulls):.3f} s on {len(full_text)} characters "
        f"against {min(shorts):.4f} s on {len(short_text)}"
    )
