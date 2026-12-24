"""Expert opinion representation."""

from __future__ import annotations

from dataclasses import dataclass

from src.models.fuzzy_number import FuzzyTriangleNumber


@dataclass(frozen=True, slots=True)
class ExpertOpinion:
    """
    Immutable representation of single expert's opinion.

    Combines expert identifier with their fuzzy triangular number opinion.
    Supports equality and hashing only, with no ordering. Sort opinions with an
    explicit key, such as ``BeCoMeCalculator.sort_by_centroid``.

    :ivar expert_id: Unique identifier for the expert
    :ivar opinion: Expert's assessment as FuzzyTriangleNumber
    :ivar centroid: Centroid of the opinion (computed property)
    """

    expert_id: str
    opinion: FuzzyTriangleNumber

    @property
    def centroid(self) -> float:
        """
        Centroid of the expert's opinion.

        :return: Centroid value of the opinion
        """
        return self.opinion.centroid

    def __str__(self) -> str:
        """Return human-readable string representation."""
        return f"{self.expert_id}: {self.opinion}"
