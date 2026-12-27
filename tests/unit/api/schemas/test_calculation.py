"""Tests for calculation schemas."""

import math
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from api.db.models import CalculationResult
from api.schemas.calculation import CalculationResultResponse, ExpertInput, FuzzyNumberOutput
from src.interpreters.agreement_level import AgreementLevel
from src.interpreters.likert_interpreter import LikertDecision
from src.models.fuzzy_number import FuzzyTriangleNumber


class TestExpertInputValidation:
    """Validation tests for ExpertInput schema."""

    def test_valid_input_accepted(self):
        """
        GIVEN valid fuzzy number values
        WHEN ExpertInput is created
        THEN no validation error is raised
        """
        # WHEN/THEN
        expert = ExpertInput(name="Test", lower=5.0, peak=10.0, upper=15.0)
        assert expert.lower == 5.0
        assert expert.peak == 10.0
        assert expert.upper == 15.0

    def test_nan_value_rejected(self):
        """
        GIVEN NaN value in fuzzy number
        WHEN ExpertInput is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="finite"):
            ExpertInput(name="Test", lower=5.0, peak=math.nan, upper=15.0)

    def test_positive_infinity_rejected(self):
        """
        GIVEN positive infinity value in fuzzy number
        WHEN ExpertInput is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="finite"):
            ExpertInput(name="Test", lower=5.0, peak=10.0, upper=math.inf)

    def test_negative_infinity_rejected(self):
        """
        GIVEN negative infinity value in fuzzy number
        WHEN ExpertInput is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="finite"):
            ExpertInput(name="Test", lower=-math.inf, peak=10.0, upper=15.0)


class TestExpertInputSizeLimits:
    """ExpertInput bounds string and numeric input to keep payloads sane."""

    def test_name_over_max_length_rejected(self):
        """GIVEN an over-long expert name WHEN ExpertInput is created THEN it is rejected."""
        with pytest.raises(ValidationError):
            ExpertInput(name="x" * 201, lower=5.0, peak=10.0, upper=15.0)

    def test_extreme_magnitude_rejected(self):
        """GIVEN a value beyond the accepted magnitude WHEN created THEN it is rejected."""
        with pytest.raises(ValidationError):
            ExpertInput(name="Test", lower=0.0, peak=0.0, upper=1e16)


class TestExpertInputConstraints:
    """Tests for ExpertInput fuzzy constraints validation."""

    def test_lower_greater_than_peak_rejected(self):
        """
        GIVEN lower > peak
        WHEN ExpertInput is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="lower <= peak <= upper"):
            ExpertInput(name="Expert", lower=15.0, peak=10.0, upper=20.0)

    def test_peak_greater_than_upper_rejected(self):
        """
        GIVEN peak > upper
        WHEN ExpertInput is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="lower <= peak <= upper"):
            ExpertInput(name="Expert", lower=5.0, peak=25.0, upper=20.0)

    def test_equal_values_accepted(self):
        """
        GIVEN lower == peak == upper
        WHEN ExpertInput is created
        THEN no error is raised (degenerate case is valid)
        """
        # WHEN
        expert = ExpertInput(name="Expert", lower=10.0, peak=10.0, upper=10.0)

        # THEN
        assert expert.lower == 10.0
        assert expert.peak == 10.0
        assert expert.upper == 10.0


class TestFuzzyNumberOutputFromDomain:
    """Tests for FuzzyNumberOutput.from_domain method."""

    def test_creates_output_from_domain(self):
        """
        GIVEN a FuzzyTriangleNumber domain object
        WHEN from_domain is called
        THEN FuzzyNumberOutput is created with correct values
        """
        # GIVEN
        fuzzy = FuzzyTriangleNumber(lower_bound=5.0, peak=10.0, upper_bound=15.0)

        # WHEN
        output = FuzzyNumberOutput.from_domain(fuzzy)

        # THEN
        assert output.lower == 5.0
        assert output.peak == 10.0
        assert output.upper == 15.0
        assert output.centroid == fuzzy.centroid

    def test_centroid_calculated_correctly(self):
        """
        GIVEN a FuzzyTriangleNumber
        WHEN from_domain is called
        THEN centroid matches (lower + peak + upper) / 3
        """
        # GIVEN
        fuzzy = FuzzyTriangleNumber(lower_bound=0.0, peak=6.0, upper_bound=12.0)
        expected_centroid = (0.0 + 6.0 + 12.0) / 3

        # WHEN
        output = FuzzyNumberOutput.from_domain(fuzzy)

        # THEN
        assert output.centroid == expected_centroid


class TestCalculationResultResponseFromModel:
    """Tests for CalculationResultResponse.from_model method."""

    @pytest.mark.parametrize(
        ("verdict", "likert"),
        [
            (
                LikertDecision(likert_value=75, decision_text="Rather agree"),
                (75, "Rather agree"),
            ),
            (None, (None, None)),
        ],
        ids=["with-verdict", "without-verdict"],
    )
    def test_creates_response_from_stored_result(self, verdict, likert):
        """
        GIVEN a stored calculation and the two readings derived from its project
        WHEN from_model is called
        THEN every field carries the stored number or the reading it was given
        """
        # GIVEN
        result = CalculationResult(
            project_id=uuid4(),
            best_compromise_lower=1.0,
            best_compromise_peak=2.0,
            best_compromise_upper=6.0,
            arithmetic_mean_lower=4.0,
            arithmetic_mean_peak=5.0,
            arithmetic_mean_upper=9.0,
            median_lower=7.0,
            median_peak=8.0,
            median_upper=12.0,
            max_error=1.5,
            num_experts=3,
            calculated_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
        )

        # WHEN
        response = CalculationResultResponse.from_model(
            result, agreement_level=AgreementLevel.MODERATE, verdict=verdict
        )

        # THEN
        assert response.best_compromise == FuzzyNumberOutput.from_bounds(1.0, 2.0, 6.0)
        assert response.arithmetic_mean == FuzzyNumberOutput.from_bounds(4.0, 5.0, 9.0)
        assert response.median == FuzzyNumberOutput.from_bounds(7.0, 8.0, 12.0)
        assert response.max_error == 1.5
        assert response.num_experts == 3
        assert response.agreement_level is AgreementLevel.MODERATE
        assert (response.likert_value, response.likert_decision) == likert
        assert response.model_dump()["likert_recommendation"] is None
        assert response.calculated_at == result.calculated_at

    def test_the_schema_marks_the_recommendation_as_deprecated(self):
        """
        GIVEN the schema of the result that the API documentation shows
        WHEN the field likert_recommendation is read in it
        THEN the schema keeps the field and marks it as deprecated
        """
        # WHEN
        field = CalculationResultResponse.model_json_schema()["properties"]["likert_recommendation"]

        # THEN
        assert field["deprecated"] is True
        assert field["description"].startswith("Always null")
