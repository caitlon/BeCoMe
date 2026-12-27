"""The application reads the confidence level of each Excel reference case."""

import pytest

from api.db.models import Project
from api.services.agreement_level import derive_agreement
from src.calculators.become_calculator import BeCoMeCalculator
from tests.reference.budget_case import BUDGET_CASE
from tests.reference.floods_case import FLOODS_CASE
from tests.reference.pendlers_case import PENDLERS_CASE


class TestReferenceCaseLevels:
    """Confidence level of the reference cases on their 0-100 scale."""

    @pytest.mark.parametrize(
        ("case_data", "expected_level"),
        [
            (BUDGET_CASE, "high"),
            (FLOODS_CASE, "moderate"),
            (PENDLERS_CASE, "moderate"),
        ],
        ids=["BUDGET", "FLOODS", "PENDLERS"],
    )
    def test_the_application_shows_the_level_of_the_case(
        self, calculator: BeCoMeCalculator, case_data: dict, expected_level: str
    ) -> None:
        """Each case gets its level from the maximum error of its panel."""
        # GIVEN the panel of the case in a project on its 0-100 scale
        result = calculator.calculate_compromise(case_data["opinions"])
        project = Project(name="Case", scale_min=0.0, scale_max=100.0, scale_unit="%")

        # WHEN the application reads the maximum error
        level = derive_agreement(project, result.max_error)

        # THEN it shows the level of the case
        assert level.value == expected_level
