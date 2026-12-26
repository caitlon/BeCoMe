"""Say in words how the opinions of a project lie on its scale.

A small model shown a list of opinions invents groups that are not there, whatever the
prompt says, but it repeats a sentence of the data. So the code counts from the list what
anybody can count by hand (from where to where the opinions reach, and which gaps between
neighbours stand out) and the opinions block says it. It is a description of the list and
not a measure of agreement, which the application does not have.
"""

from collections.abc import Sequence
from itertools import pairwise
from math import isclose

from api.assistant.agent.prompt import format_number

#: A gap is worth naming from this share of the scale width on. Below it a close panel with
#: one opinion slightly aside would read as two groups.
STANDOUT_SHARE = 0.15
#: How many times wider than every gap that does not stand out a gap that does is.
STANDOUT_RATIO = 2


def _reaches(gap: float, limit: float) -> bool:
    """Tell whether a gap is at least as wide as a limit.

    A centroid is a third of a sum, so two gaps of the same width can differ in the last digits.

    :param gap: The gap.
    :param limit: The limit.
    :return: True from the limit on, a difference that small left out.
    """
    return gap > limit or isclose(gap, limit)


def _standing_out(gaps: Sequence[float], scale_width: float) -> list[int]:
    """Find the gaps that stand out from the others.

    They are the widest gaps, each at least :data:`STANDOUT_SHARE` of the scale and at
    least :data:`STANDOUT_RATIO` times the widest gap left. At most half of the gaps can
    stand out: when most of them are wide, wide is what is usual in that list. Equal gaps
    therefore never do, and neither does the only gap between two opinions.

    :param gaps: The distances between neighbouring centroids, in the order of the list.
    :param scale_width: The width of the project's scale.
    :return: The indexes of the gaps that stand out, in the order of the list.
    """
    widest_first = sorted(range(len(gaps)), key=gaps.__getitem__, reverse=True)
    for count in range(len(gaps) // 2, 0, -1):
        narrowest, next_one = gaps[widest_first[count - 1]], gaps[widest_first[count]]
        limits = (STANDOUT_SHARE * scale_width, STANDOUT_RATIO * next_one)
        if all(_reaches(narrowest, limit) for limit in limits):
            return sorted(widest_first[:count])
    return []


def listed(parts: Sequence[str]) -> str:
    """Join two or more parts as a list in a sentence, or give the only one back.

    :param parts: The parts, at least one.
    :return: ``"a"``, ``"a and b"`` or ``"a, b and c"``.
    """
    *first, last = parts
    return f"{', '.join(first)} and {last}" if first else last


def _groups(centroids: Sequence[float], cuts: Sequence[int]) -> tuple[str, list[str]]:
    """Describe the groups that the gaps that stand out leave.

    :param centroids: The centroids of all opinions, the lowest first.
    :param cuts: The indexes of those gaps; the gap ``i`` follows the opinion ``i``.
    :return: The sentences and their numbers, as :func:`describe_spread` returns them.
    """
    edges = [0, *(cut + 1 for cut in cuts), len(centroids)]
    values = [str(len(cuts) + 1)]
    groups = []
    for start, end in pairwise(edges):
        size = str(end - start)
        low, high = format_number(centroids[start]), format_number(centroids[end - 1])
        groups.append(f"{size} at {low}" if end - start == 1 else f"{size} from {low} to {high}")
        values += [size, low, high]
    gaps = [format_number(centroids[cut + 1] - centroids[cut]) for cut in cuts]
    are = "gap between them is" if len(gaps) == 1 else "gaps between them are"
    text = f"The opinions fall into {values[0]} groups: {listed(groups)}. The {are} {listed(gaps)}."
    return text, [*values, *gaps]


def describe_spread(centroids: Sequence[float], scale_width: float) -> tuple[str, list[str]]:
    """Describe how a project's opinions lie on its scale.

    :param centroids: The centroids of all opinions, the lowest first.
    :param scale_width: The width of the project's scale, above zero.
    :return: The sentences for the opinions block and every number in them, as written, for
        the number check. Fewer than two opinions have no spread: an empty text, no numbers.
    """
    if len(centroids) < 2:
        return "", []
    gaps = [after - before for before, after in pairwise(centroids)]
    if cuts := _standing_out(gaps, scale_width):
        return _groups(centroids, cuts)
    span = centroids[-1] - centroids[0]
    apart, share = format_number(span), format_number(100 * span / scale_width)
    if len(centroids) == 2:
        text = f"The two opinions are {apart} apart, which is {share} % of the scale width."
        return text, [apart, share]
    count, widest = str(len(centroids)), format_number(max(gaps))
    low, high = format_number(centroids[0]), format_number(centroids[-1])
    text = (
        f"The {count} opinions lie from {low} to {high}, a distance of {apart}, "
        f"which is {share} % of the scale width. "
        f"No separate groups can be named: the widest gap between neighbours is {widest}."
    )
    return text, [count, low, high, apart, share, widest]
