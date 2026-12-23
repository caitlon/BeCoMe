"""Tests for the confidence level read from max error and the width of the scale."""

import pytest

from src.interpreters.agreement_level import (
    HIGH_SHARE,
    MODERATE_SHARE,
    AgreementLevel,
    interpret_agreement,
)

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
