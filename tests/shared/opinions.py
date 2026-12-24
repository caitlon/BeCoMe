"""Builds expert opinions from triples of numbers.

Kept apart from ``tests/shared/helpers.py``, which imports the API and its packages, because the
core library's tests must run without them.
"""

from collections.abc import Sequence

from src.models.expert_opinion import ExpertOpinion
from src.models.fuzzy_number import FuzzyTriangleNumber


def make_opinions(
    *triples: tuple[float, float, float], ids: Sequence[str] | None = None
) -> list[ExpertOpinion]:
    """Build one opinion for each triple.

    :param triples: Lower bound, peak and upper bound of each expert's fuzzy number
    :param ids: Expert ids in the order of the triples; E1, E2 and so on when omitted
    :return: The opinions in the order of the triples
    """
    if ids is None:
        ids = [f"E{i}" for i in range(1, len(triples) + 1)]
    return [
        ExpertOpinion(expert_id=expert_id, opinion=FuzzyTriangleNumber(*triple))
        for expert_id, triple in zip(ids, triples, strict=True)
    ]
