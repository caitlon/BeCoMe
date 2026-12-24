"""Unit tests for arithmetic mean calculation in BeCoMeCalculator."""

import pytest

from src.exceptions import EmptyOpinionsError
from tests.shared.opinions import make_opinions


@pytest.fixture
def two_experts_decimal_opinions():
    """Provide opinions from two experts with decimal values."""
    return make_opinions((2.5, 5.5, 8.5), (3.5, 6.5, 9.5))


@pytest.fixture
def two_experts_independent_components():
    """Provide opinions with independent component values for testing."""
    return make_opinions((10.0, 10.0, 10.0), (20.0, 30.0, 40.0))


class TestBeCoMeCalculatorArithmeticMean:
    """Test cases for arithmetic mean calculation."""

    def test_arithmetic_mean_with_three_experts(self, calculator, three_experts_opinions):
        """Test arithmetic mean with three sequential expert opinions."""
        # GIVEN
        expected_lower = 6.0
        expected_peak = 9.0
        expected_upper = 12.0

        # WHEN
        result = calculator.calculate_arithmetic_mean(three_experts_opinions)

        # THEN
        assert result.lower_bound == expected_lower
        assert result.peak == expected_peak
        assert result.upper_bound == expected_upper

    def test_arithmetic_mean_with_single_expert(self, calculator, single_expert_opinion):
        """Test arithmetic mean with single expert returns unchanged values."""
        # WHEN
        result = calculator.calculate_arithmetic_mean(single_expert_opinion)

        # THEN
        assert result.lower_bound == 5.0
        assert result.peak == 10.0
        assert result.upper_bound == 15.0

    def test_arithmetic_mean_with_decimal_values(self, calculator, two_experts_decimal_opinions):
        """Test arithmetic mean correctly handles decimal values."""
        # WHEN
        result = calculator.calculate_arithmetic_mean(two_experts_decimal_opinions)

        # THEN
        assert result.lower_bound == 3.0
        assert result.peak == 6.0
        assert result.upper_bound == 9.0

    def test_arithmetic_mean_empty_list_raises_error(self, calculator):
        """Test that empty opinions list raises EmptyOpinionsError."""
        # WHEN/THEN
        with pytest.raises(EmptyOpinionsError) as exc_info:
            calculator.calculate_arithmetic_mean([])

        assert "empty" in str(exc_info.value).lower()

    def test_arithmetic_mean_component_independence(
        self, calculator, two_experts_independent_components
    ):
        """Test that each fuzzy number component is calculated independently."""
        # WHEN
        result = calculator.calculate_arithmetic_mean(two_experts_independent_components)

        # THEN
        assert result.lower_bound == 15.0
        assert result.peak == 20.0
        assert result.upper_bound == 25.0
