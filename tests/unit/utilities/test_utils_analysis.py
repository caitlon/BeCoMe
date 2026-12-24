"""Unit tests for examples.utils.analysis module."""

from pathlib import Path
from types import ModuleType

import pytest

import examples
from api.db.models import Project
from api.services.agreement_level import derive_agreement
from examples import analyze_budget_case, analyze_floods_case, analyze_pendlers_case
from examples.utils.analysis import calculate_agreement_level
from examples.utils.data_loading import load_data_from_txt
from examples.utils.labels import AnalysisLabels
from examples.utils.locales import CS_ANALYSIS, EN_ANALYSIS
from src.calculators.become_calculator import BeCoMeCalculator
from src.interpreters.agreement_level import HIGH_SHARE, MODERATE_SHARE

WIDTH = 100.0


class TestCalculateAgreementLevel:
    """Test cases for calculate_agreement_level function."""

    @pytest.mark.parametrize(
        ("labels", "expected"),
        [
            (None, ("high", "moderate", "low")),
            (EN_ANALYSIS, ("high", "moderate", "low")),
            (CS_ANALYSIS, ("vysoká", "střední", "nízká")),
        ],
    )
    def test_each_level_gets_the_label_of_the_locale(
        self, labels: AnalysisLabels | None, expected: tuple[str, str, str]
    ) -> None:
        """One error inside each level comes back as that locale's word for it."""
        # GIVEN one error in each level on a scale 100 wide
        errors = (HIGH_SHARE * WIDTH, MODERATE_SHARE * WIDTH, WIDTH)

        # WHEN they are labelled
        results = tuple(calculate_agreement_level(error, WIDTH, labels) for error in errors)

        # THEN each carries the locale's label
        assert results == expected

    def test_the_label_depends_on_the_width_of_the_scale(self) -> None:
        """The width passed in reaches the rule."""
        # GIVEN one absolute error
        max_error = 5.0

        # WHEN it is labelled on a narrow scale and on a wide one
        narrow = calculate_agreement_level(max_error, 5.0)
        wide = calculate_agreement_level(max_error, 10000.0)

        # THEN the labels differ
        assert (narrow, wide) == ("low", "high")


class TestExampleAndApplicationAgree:
    """The example scripts and the application read one rule."""

    @pytest.mark.parametrize(
        ("example", "data_name", "expected_level"),
        [
            (analyze_budget_case, "budget_case.txt", "high"),
            (analyze_floods_case, "floods_case.txt", "moderate"),
            (analyze_pendlers_case, "pendlers_case.txt", "moderate"),
        ],
    )
    def test_the_example_prints_the_level_the_application_shows(
        self,
        example: ModuleType,
        data_name: str,
        expected_level: str,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The same data gives the same level in the script and in the app."""
        # GIVEN the panel of the case in a project on its 0-100 scale
        data_file = Path(examples.__file__).parent / "data" / data_name
        opinions, _ = load_data_from_txt(str(data_file))
        result = BeCoMeCalculator().calculate_compromise(opinions)
        project = Project(name="Case", scale_min=0.0, scale_max=100.0, scale_unit="%")

        # WHEN the example runs and the application reads the same error
        example.main()
        level = derive_agreement(project, result.max_error)

        # THEN the example prints that level, read on the width of the same scale
        assert project.scale_max - project.scale_min == example.SCALE_WIDTH
        assert level.value == expected_level
        assert f"Confidence: {level.value.upper()}\n" in capsys.readouterr().out
