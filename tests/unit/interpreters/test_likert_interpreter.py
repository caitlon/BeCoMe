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
        "lower,peak,upper,expected_value,expected_text,recommendation_keyword",
        [
            (0, 5, 10, 0, "Strongly disagree", "not recommended"),
            (20, 25, 30, 25, "Rather disagree", "revision"),
            (45, 50, 55, 50, "Neutral", "further analysis"),
            (70, 75, 80, 75, "Rather agree", "recommended"),
            (95, 100, 100, 100, "Strongly agree", "strongly recommended"),
        ],
        ids=["strongly_disagree", "rather_disagree", "neutral", "rather_agree", "strongly_agree"],
    )
    def test_interpret_all_likert_values(
        self,
        interpreter,
        lower,
        peak,
        upper,
        expected_value,
        expected_text,
        recommendation_keyword,
    ):
        """Test interpretation for all standard Likert scale values."""
        # GIVEN
        fuzzy = FuzzyTriangleNumber(lower, peak, upper)

        # WHEN
        decision = interpreter.interpret(fuzzy)

        # THEN
        assert decision.likert_value == expected_value
        assert decision.decision_text == expected_text
        assert recommendation_keyword in decision.recommendation.lower()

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
