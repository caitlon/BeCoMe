"""Tests for the adapter that reads a project's Δmax as a confidence level."""

import pytest

from api.db.models import Project
from api.services.agreement_level import derive_agreement
from src.interpreters.agreement_level import HIGH_SHARE, AgreementLevel


def _project(scale_min: float = 0.0, scale_max: float = 100.0) -> Project:
    """Build a project carrying only the scale the reading depends on."""
    return Project(name="P", scale_min=scale_min, scale_max=scale_max, scale_unit="%")


class TestDeriveAgreement:
    """What the adapter adds to the rule: the width of the project's scale."""

    def test_the_width_is_max_minus_min_not_max(self):
        """A scale from 100 to 200 is 100 wide, not 200."""
        # GIVEN a scale that does not start at zero
        project = _project(scale_min=100.0, scale_max=200.0)

        # WHEN the error is just beyond the high share of the width
        level = derive_agreement(project, HIGH_SHARE * 100.0 + 0.001)

        # THEN it reads as moderate, which dividing by the upper bound would not give
        assert level is AgreementLevel.MODERATE

    def test_a_negative_lower_bound_uses_the_full_width(self):
        """A scale can start below zero; the width is max minus min, not max."""
        # GIVEN a scale from -50 to 50, so 100 wide
        project = _project(scale_min=-50.0, scale_max=50.0)

        # WHEN the error is the high share of that width
        level = derive_agreement(project, HIGH_SHARE * 100.0)

        # THEN it reads as high, exactly as it would from 0 to 100
        assert level is AgreementLevel.HIGH

    @pytest.mark.parametrize(
        ("scale_max", "max_error", "expected"),
        [(40.0, 3.01, AgreementLevel.LOW), (1010.0, 50.0, AgreementLevel.HIGH)],
        ids=["narrower", "wider"],
    )
    def test_a_scale_that_is_not_100_wide_is_read_on_its_own_width(
        self, scale_max: float, max_error: float, expected: AgreementLevel
    ):
        """The width comes from the project, whatever it is."""
        # GIVEN a scale 30 or 1000 wide
        project = _project(scale_min=10.0, scale_max=scale_max)

        # WHEN the error is read
        level = derive_agreement(project, max_error)

        # THEN it reads as its share of that width, not of 100
        assert level is expected

    def test_a_negative_error_reaches_the_caller_as_an_error(self):
        """The refusal of the rule is not swallowed on the way out."""
        # GIVEN a project on a 0-100 scale
        project = _project()

        # WHEN a negative error somehow reaches the reading
        # THEN it refuses
        with pytest.raises(ValueError, match="must not be negative"):
            derive_agreement(project, -60.0)
