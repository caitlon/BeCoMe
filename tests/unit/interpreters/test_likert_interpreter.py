"""Unit tests for Likert scale interpretation classes."""

import pytest

from src.interpreters.likert_interpreter import LikertDecision, LikertDecisionInterpreter
from src.models.fuzzy_number import FuzzyTriangleNumber


@pytest.fixture
def interpreter():
    """Fixture providing LikertDecisionInterpreter instance for tests.

    :return: LikertDecisionInterpreter instance
    """
    return LikertDecisionInterpreter()


class TestLikertDecision:
    """Test cases for LikertDecision value object."""

    def test_immutability(self):
        """Test that LikertDecision is immutable (frozen dataclass)."""
        # GIVEN
        decision = LikertDecision(
            likert_value=50,
            decision_text="Neutral",
            recommendation="Requires analysis",
        )

        # WHEN/THEN
        with pytest.raises(AttributeError):
            decision.likert_value = 75  # type: ignore[misc]


class TestLikertDecisionInterpreter:
    """Test cases for LikertDecisionInterpreter."""

    @pytest.mark.parametrize(
        "bounds,expected",
        [
            (
                (0, 5, 10),
                LikertDecision(
                    0, "Strongly disagree", "Policy is not recommended and should be rejected"
                ),
            ),
            (
                (20, 25, 30),
                LikertDecision(
                    25, "Rather disagree", "Policy needs significant revision before consideration"
                ),
            ),
            (
                (45, 50, 55),
                LikertDecision(
                    50, "Neutral", "Policy requires further analysis and stakeholder input"
                ),
            ),
            (
                (70, 75, 80),
                LikertDecision(75, "Rather agree", "Policy is recommended with minor adjustments"),
            ),
            (
                (95, 100, 100),
                LikertDecision(
                    100, "Strongly agree", "Policy is strongly recommended for implementation"
                ),
            ),
        ],
        ids=["strongly_disagree", "rather_disagree", "neutral", "rather_agree", "strongly_agree"],
    )
    def test_interpret_all_likert_values(self, interpreter, bounds, expected):
        """Test the value and both full texts of every level of the scale."""
        # GIVEN
        fuzzy = FuzzyTriangleNumber(*bounds)

        # WHEN
        decision = interpreter.interpret(fuzzy)

        # THEN
        assert decision == expected

    @pytest.mark.parametrize(
        "bounds,expected_value",
        [((35, 37.5, 40), 25), ((30, 35, 49), 50)],
        ids=["tie", "centroid_above_the_midpoint_peak_below"],
    )
    def test_the_centroid_picks_the_level_and_a_tie_the_lower_one(
        self, interpreter, bounds, expected_value
    ):
        """Test both sides of the midpoint between two levels."""
        # GIVEN
        fuzzy = FuzzyTriangleNumber(*bounds)

        # WHEN
        decision = interpreter.interpret(fuzzy)

        # THEN
        assert decision.likert_value == expected_value
