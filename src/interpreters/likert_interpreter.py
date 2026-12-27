"""Likert scale interpreter for fuzzy numbers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.models.fuzzy_number import FuzzyTriangleNumber


@dataclass(frozen=True)
class LikertDecision:
    """
    Decision result based on Likert scale interpretation.

    Immutable value object containing Likert interpretation results.

    :ivar likert_value: Closest Likert scale value (0, 25, 50, 75, or 100)
    :ivar decision_text: Human-readable description of the decision
    :ivar recommendation: Action recommendation based on the decision
    :ivar upper_value: The level above likert_value when the result lies exactly halfway
        between the two, None otherwise
    """

    likert_value: int
    decision_text: str
    recommendation: str
    upper_value: int | None = None


_LEVELS: dict[int, tuple[str, str]] = {
    0: ("Strongly disagree", "Policy is not recommended and should be rejected"),
    25: ("Rather disagree", "Policy needs significant revision before consideration"),
    50: ("Neutral", "Policy requires further analysis and stakeholder input"),
    75: ("Rather agree", "Policy is recommended with minor adjustments"),
    100: ("Strongly agree", "Policy is strongly recommended for implementation"),
}


class LikertDecisionInterpreter:
    """
    Interprets fuzzy numbers using Likert scale for decision-making.

    Likert scale (0-100) with five levels:
    - 0:   Strongly disagree
    - 25:  Rather disagree
    - 50:  Neutral
    - 75:  Rather agree
    - 100: Strongly agree

    A centroid exactly halfway between two levels reads as the lower one, and the decision
    names the upper one beside it.
    """

    def interpret(self, fuzzy_number: FuzzyTriangleNumber) -> LikertDecision:
        """
        Interpret fuzzy number using Likert scale.

        Finds closest Likert value to fuzzy number's centroid and
        generates decision text and recommendation.

        :param fuzzy_number: Fuzzy triangular number to interpret
        :return: LikertDecision with interpretation results
        """
        # Float arithmetic can put a centroid that is a midpoint in decimals a hair above it.
        # Rounded, it is the midpoint, and two levels are at one distance from it.
        centroid = round(fuzzy_number.centroid, 9)
        distance = min(abs(level - centroid) for level in _LEVELS)
        likert_value, *above = (level for level in _LEVELS if abs(level - centroid) == distance)
        decision_text, recommendation = _LEVELS[likert_value]

        return LikertDecision(
            likert_value=likert_value,
            decision_text=decision_text,
            recommendation=recommendation,
            upper_value=above[0] if above else None,
        )
