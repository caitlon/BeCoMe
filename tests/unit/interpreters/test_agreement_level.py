"""Tests for the confidence level read from max error and the width of the scale."""

import pytest

from src.calculators.become_calculator import BeCoMeCalculator
from src.interpreters.agreement_level import (
    HIGH_SHARE,
    MODERATE_SHARE,
    AgreementLevel,
    interpret_agreement,
)
from src.models.expert_opinion import ExpertOpinion
from src.models.fuzzy_number import FuzzyTriangleNumber

WIDTH = 100.0
STEP = 1e-6


class TestBounds:
    """Each bound belongs to the level below it."""

    @pytest.mark.parametrize(
        ("max_error", "expected"),
        [
            (0.0, AgreementLevel.HIGH),
            (HIGH_SHARE * WIDTH - STEP, AgreementLevel.HIGH),
            (HIGH_SHARE * WIDTH, AgreementLevel.HIGH),
            (HIGH_SHARE * WIDTH + STEP, AgreementLevel.MODERATE),
            (MODERATE_SHARE * WIDTH - STEP, AgreementLevel.MODERATE),
            (MODERATE_SHARE * WIDTH, AgreementLevel.MODERATE),
            (MODERATE_SHARE * WIDTH + STEP, AgreementLevel.LOW),
            (WIDTH, AgreementLevel.LOW),
        ],
    )
    def test_both_bounds_are_inclusive(self, max_error: float, expected: AgreementLevel):
        """A max error exactly on a bound reads as the closer of the two levels."""
        # WHEN the error is read on a scale 100 wide
        level = interpret_agreement(max_error, WIDTH)

        # THEN it reads as the expected level
        assert level is expected

    def test_the_reading_is_relative_to_the_width(self):
        """The same max error means different things on different widths."""
        # GIVEN an error just beyond the moderate bound of a narrow scale
        max_error = MODERATE_SHARE * 10.0 + STEP

        # WHEN it is read on that scale and on one a thousand times wider
        narrow = interpret_agreement(max_error, 10.0)
        wide = interpret_agreement(max_error, 10000.0)

        # THEN the narrow scale calls it low and the wide one high
        assert narrow is AgreementLevel.LOW
        assert wide is AgreementLevel.HIGH


class TestChosenBounds:
    """High ends at 5 percent of the scale width and Moderate at 10 percent."""

    @pytest.mark.parametrize(
        ("scale_width", "max_error", "expected"),
        [
            (100.0, 4.99, AgreementLevel.HIGH),
            (100.0, 5.0, AgreementLevel.HIGH),
            (100.0, 5.01, AgreementLevel.MODERATE),
            (100.0, 9.99, AgreementLevel.MODERATE),
            (100.0, 10.0, AgreementLevel.MODERATE),
            (100.0, 10.01, AgreementLevel.LOW),
            (30.0, 1.49, AgreementLevel.HIGH),
            (30.0, 1.5, AgreementLevel.HIGH),
            (30.0, 1.51, AgreementLevel.MODERATE),
            (30.0, 2.99, AgreementLevel.MODERATE),
            (30.0, 3.0, AgreementLevel.MODERATE),
            (30.0, 3.01, AgreementLevel.LOW),
            (7.0, 0.34, AgreementLevel.HIGH),
            (7.0, 0.35, AgreementLevel.HIGH),
            (7.0, 0.36, AgreementLevel.MODERATE),
            (7.0, 0.69, AgreementLevel.MODERATE),
            (7.0, 0.7, AgreementLevel.MODERATE),
            (7.0, 0.71, AgreementLevel.LOW),
        ],
    )
    def test_the_bounds_are_five_and_ten_percent_of_the_width(
        self, scale_width: float, max_error: float, expected: AgreementLevel
    ):
        """The percentages hold on any width, not only on a 0-100 scale."""
        # WHEN the error is read on a scale of that width
        level = interpret_agreement(max_error, scale_width)

        # THEN it reads as the expected level
        assert level is expected

    @pytest.mark.parametrize(
        ("max_error", "expected"),
        [
            (5.0 * (1 + 1e-6), AgreementLevel.MODERATE),
            (10.0 * (1 + 1e-6), AgreementLevel.LOW),
        ],
    )
    def test_the_rounding_tolerance_does_not_move_a_bound(
        self, max_error: float, expected: AgreementLevel
    ):
        """An error past a bound by more than float noise reads as the next level."""
        # WHEN an error a millionth above a bound is read
        level = interpret_agreement(max_error, 100.0)

        # THEN it is no longer within the bound
        assert level is expected

    @pytest.mark.parametrize(
        ("scale_min", "scale_max", "values", "expected"),
        [
            (10.0, 13.0, (10.15, 11.8, 12.25, 12.7), AgreementLevel.HIGH),
            (0.1, 3.1, (0.85, 1.0, 2.2, 2.5, 2.95), AgreementLevel.HIGH),
            (1.0, 2.0, (1.2, 1.7, 1.8, 1.9), AgreementLevel.HIGH),
            (10.0, 11.0, (10.05, 10.35, 10.35, 11.0, 11.0), AgreementLevel.MODERATE),
        ],
    )
    def test_a_panel_exactly_on_a_bound_reads_as_the_closer_level(
        self,
        scale_min: float,
        scale_max: float,
        values: tuple[float, ...],
        expected: AgreementLevel,
    ):
        """Float arithmetic puts these shares a hair above 5 or 10 percent."""
        # GIVEN a panel of crisp opinions whose share is a bound in exact arithmetic
        opinions = [
            ExpertOpinion(f"E{index}", FuzzyTriangleNumber(value, value, value))
            for index, value in enumerate(values)
        ]
        result = BeCoMeCalculator().calculate_compromise(opinions)

        # WHEN its max error is read on the scale
        level = interpret_agreement(result.max_error, scale_max - scale_min)

        # THEN it counts as on the bound
        assert level is expected


class TestRefusals:
    """Inputs that break an invariant are refused, not interpreted."""

    def test_a_negative_error_raises_instead_of_reading_as_high(self):
        """A negative share would pass the first bound and report the opposite."""
        # WHEN a negative error reaches the rule
        # THEN it refuses
        with pytest.raises(ValueError, match="max_error must not be negative"):
            interpret_agreement(-60.0, WIDTH)

    @pytest.mark.parametrize("scale_width", [0.0, -100.0])
    def test_a_width_that_is_not_positive_raises(self, scale_width: float):
        """A scale with no width cannot put a max error into proportion."""
        # WHEN the width is zero or negative
        # THEN it refuses
        with pytest.raises(ValueError, match="scale_width must be positive"):
            interpret_agreement(5.0, scale_width)
