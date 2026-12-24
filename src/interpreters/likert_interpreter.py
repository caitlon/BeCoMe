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
    """

    likert_value: int
    decision_text: str
    recommendation: str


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

    A centroid exactly halfway between two levels reads as the lower one.
    """

    def interpret(self, fuzzy_number: FuzzyTriangleNumber) -> LikertDecision:
        """
        Interpret fuzzy number using Likert scale.

        Finds closest Likert value to fuzzy number's centroid and
        generates decision text and recommendation.

        :param fuzzy_number: Fuzzy triangular number to interpret
        :return: LikertDecision with interpretation results
        """
        centroid = fuzzy_number.centroid
        # Float arithmetic can put a centroid that is a midpoint in decimals a hair above it.
        # Rounded, its two distances are equal, and min takes the first level, the lower one.
        likert_value = min(_LEVELS, key=lambda level: round(abs(level - centroid), 9))
        decision_text, recommendation = _LEVELS[likert_value]

        return LikertDecision(
            likert_value=likert_value,
            decision_text=decision_text,
            recommendation=recommendation,
        )
