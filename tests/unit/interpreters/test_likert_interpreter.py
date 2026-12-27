"""Unit tests for Likert scale interpretation classes."""

from decimal import Decimal

import pytest

from src.calculators.become_calculator import BeCoMeCalculator
from src.interpreters.likert_interpreter import LikertDecision, LikertDecisionInterpreter
from src.models.expert_opinion import ExpertOpinion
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

    @pytest.mark.parametrize(
        "bounds,expected_value",
        [
            ((5, 12.5, 20), 0),
            ((30.1, 39.2, 43.2), 25),
            ((4.23, 37.84, 70.43), 25),
            ((60.1, 62.7, 64.7), 50),
            ((85.4, 88.5, 88.6), 75),
        ],
    )
    def test_a_midpoint_in_decimals_reads_as_the_lower_level(
        self, interpreter, bounds, expected_value
    ):
        """Test a centroid that is a midpoint in decimals, whatever its float comes to."""
        # GIVEN bounds whose decimals add up to three times a midpoint
        midpoint = Decimal(expected_value) + Decimal("12.5")
        assert sum(Decimal(str(bound)) for bound in bounds) == 3 * midpoint

        # WHEN
        decision = interpreter.interpret(FuzzyTriangleNumber(*bounds))

        # THEN
        assert (decision.likert_value, decision.upper_value) == (
            expected_value,
            expected_value + 25,
        )

    @pytest.mark.parametrize("centroid", [0, 24, 25, 50, 100, 12.4, 37.499, 37.501, 87.51])
    def test_a_centroid_nearer_to_one_level_names_no_upper_one(self, interpreter, centroid):
        """Test that the second level is named halfway between two and nowhere else."""
        fuzzy = FuzzyTriangleNumber(centroid, centroid, centroid)

        assert interpreter.interpret(fuzzy).upper_value is None

    def test_a_midpoint_of_a_panel_of_whole_numbers_reads_as_the_lower_level(self, interpreter):
        """Test a compromise whose exact centroid is 37.5 and whose float is above it."""
        # GIVEN
        panel = [(13, 18, 90), (13, 16, 31), (12, 31, 88)]
        opinions = [
            ExpertOpinion(expert_id=str(number), opinion=FuzzyTriangleNumber(*bounds))
            for number, bounds in enumerate(panel)
        ]
        compromise = BeCoMeCalculator().calculate_compromise(opinions).best_compromise
        assert compromise.centroid > 37.5

        # WHEN
        decision = interpreter.interpret(compromise)

        # THEN
        assert (decision.likert_value, decision.upper_value) == (25, 50)

    @pytest.mark.parametrize("above", [0.1, 1e-3, 1e-6])
    def test_a_centroid_above_the_midpoint_reads_as_the_upper_level(self, interpreter, above):
        """Test that the tolerance covers float rounding and nothing a panel can enter."""
        # GIVEN
        fuzzy = FuzzyTriangleNumber(37.5 + above, 37.5 + above, 37.5 + above)

        # WHEN
        decision = interpreter.interpret(fuzzy)

        # THEN
        assert (decision.likert_value, decision.upper_value) == (50, None)
