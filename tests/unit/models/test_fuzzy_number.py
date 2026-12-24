"""Unit tests for FuzzyTriangleNumber class."""

import dataclasses

import pytest

from src.models.fuzzy_number import FuzzyTriangleNumber


class TestFuzzyTriangleNumberCreation:
    """Test cases for FuzzyTriangleNumber object creation."""

    def test_valid_creation(self, standard_fuzzy):
        """Test creating a valid fuzzy triangular number."""
        # THEN
        assert standard_fuzzy.lower_bound == 5.0
        assert standard_fuzzy.peak == 10.0
        assert standard_fuzzy.upper_bound == 15.0

    def test_creation_with_equal_values(self, equal_values_fuzzy):
        """Test creating fuzzy number where all three values are equal."""
        # THEN
        assert equal_values_fuzzy.lower_bound == 10.0
        assert equal_values_fuzzy.peak == 10.0
        assert equal_values_fuzzy.upper_bound == 10.0

    @pytest.mark.parametrize(
        "lower,peak,upper",
        [(5.0, 5.0, 10.0), (5.0, 10.0, 10.0)],
        ids=["lower_equals_peak", "peak_equals_upper"],
    )
    def test_creation_on_boundary(self, lower, peak, upper):
        """Test creating fuzzy number where two of the three values are equal."""
        # WHEN
        fuzzy = FuzzyTriangleNumber(lower_bound=lower, peak=peak, upper_bound=upper)

        # THEN
        assert fuzzy.lower_bound == lower
        assert fuzzy.peak == peak
        assert fuzzy.upper_bound == upper


class TestFuzzyTriangleNumberValidation:
    """Test cases for input validation."""

    @pytest.mark.parametrize(
        "lower,peak,upper",
        [(10.0, 5.0, 15.0), (5.0, 15.0, 10.0), (15.0, 10.0, 5.0), (20.0, 10.0, 5.0)],
        ids=["peak_below_lower", "upper_below_peak", "upper_below_lower", "all_inverted"],
    )
    def test_invalid_triangle_raises_error(self, lower, peak, upper):
        """Test that values out of order raise ValueError."""
        # WHEN/THEN
        with pytest.raises(ValueError) as exc_info:
            FuzzyTriangleNumber(lower_bound=lower, peak=peak, upper_bound=upper)

        assert "lower_bound <= peak <= upper_bound" in str(exc_info.value)


class TestFuzzyTriangleNumberCentroid:
    """Test cases for centroid calculation."""

    def test_centroid_calculation(self, standard_fuzzy):
        """Test centroid calculation with normal values."""
        # WHEN
        centroid = standard_fuzzy.centroid

        # THEN
        assert centroid == 10.0

    def test_centroid_with_equal_values(self, equal_values_fuzzy):
        """Test centroid when all values are equal."""
        # WHEN
        centroid = equal_values_fuzzy.centroid

        # THEN
        assert centroid == 10.0

    def test_centroid_with_decimals(self):
        """Test centroid calculation with decimal values."""
        # GIVEN
        fuzzy = FuzzyTriangleNumber(lower_bound=6.5, peak=8.3, upper_bound=11.2)

        # WHEN
        centroid = fuzzy.centroid

        # THEN
        assert abs(centroid - 8.666666666666666) < 1e-10

    def test_centroid_with_skewed_negative_values(self):
        """Test centroid of a lopsided triangle below zero."""
        # GIVEN
        fuzzy = FuzzyTriangleNumber(lower_bound=-100.0, peak=-90.0, upper_bound=-20.0)

        # WHEN
        centroid = fuzzy.centroid

        # THEN
        assert centroid == -70.0

    def test_centroid_from_excel_example(self):
        """Test centroid with values from Excel reference."""
        # GIVEN
        fuzzy = FuzzyTriangleNumber(lower_bound=10.0, peak=15.0, upper_bound=15.0)

        # WHEN
        centroid = fuzzy.centroid

        # THEN
        assert abs(centroid - 13.333333333333334) < 1e-10


class TestFuzzyTriangleNumberStringRepresentation:
    """Test cases for string representations."""

    def test_str_representation(self, standard_fuzzy):
        """Test __str__ method."""
        # WHEN
        str_repr = str(standard_fuzzy)

        # THEN
        assert str_repr == "(5.00, 10.00, 15.00)"

    def test_repr_representation(self, standard_fuzzy):
        """Test __repr__ method."""
        # WHEN
        repr_str = repr(standard_fuzzy)

        # THEN
        assert "FuzzyTriangleNumber" in repr_str
        assert "lower_bound=5.0" in repr_str
        assert "peak=10.0" in repr_str
        assert "upper_bound=15.0" in repr_str


class TestFuzzyTriangleNumberImmutability:
    """Test cases for immutability (frozen dataclass)."""

    @pytest.mark.parametrize(
        "attribute_name",
        ["lower_bound", "peak", "upper_bound"],
        ids=["frozen_lower_bound", "frozen_peak", "frozen_upper_bound"],
    )
    def test_frozen_attributes(self, standard_fuzzy, attribute_name):
        """Test that all attributes cannot be modified after creation."""
        # WHEN/THEN
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(standard_fuzzy, attribute_name, 20.0)

    def test_delattr_raises_error(self, standard_fuzzy):
        """Test that deleting attributes is prevented."""
        # WHEN/THEN
        with pytest.raises(dataclasses.FrozenInstanceError):
            del standard_fuzzy.lower_bound

    def test_hashable_for_use_in_sets(self):
        """Test that frozen FuzzyTriangleNumber is hashable."""
        # GIVEN
        fuzzy1 = FuzzyTriangleNumber(lower_bound=5.0, peak=10.0, upper_bound=15.0)
        fuzzy2 = FuzzyTriangleNumber(lower_bound=5.0, peak=10.0, upper_bound=15.0)
        fuzzy3 = FuzzyTriangleNumber(lower_bound=6.0, peak=11.0, upper_bound=16.0)

        # WHEN
        fuzzy_set = {fuzzy1, fuzzy2, fuzzy3}

        # THEN
        assert len(fuzzy_set) == 2


class TestFuzzyTriangleNumberEquality:
    """Test cases for equality comparison."""

    def test_equality_with_same_values(self):
        """Test that two fuzzy numbers with same values are equal."""
        # GIVEN
        fuzzy1 = FuzzyTriangleNumber(lower_bound=5.0, peak=10.0, upper_bound=15.0)
        fuzzy2 = FuzzyTriangleNumber(lower_bound=5.0, peak=10.0, upper_bound=15.0)

        # THEN
        assert fuzzy1 == fuzzy2

    def test_equality_with_non_fuzzy_number_returns_false(self, standard_fuzzy):
        """Test that comparison with non-FuzzyTriangleNumber returns False."""
        # WHEN/THEN
        assert standard_fuzzy != (5.0, 10.0, 15.0)
        assert standard_fuzzy != [5.0, 10.0, 15.0]
        assert standard_fuzzy != "5.0, 10.0, 15.0"
        assert standard_fuzzy != 10.0
        assert standard_fuzzy is not None


class TestFuzzyTriangleNumberAverage:
    """Test cases for static average method."""

    def test_average_two_fuzzy_numbers(self):
        """Test averaging two fuzzy numbers."""
        # GIVEN
        fn1 = FuzzyTriangleNumber(lower_bound=10.0, peak=15.0, upper_bound=20.0)
        fn2 = FuzzyTriangleNumber(lower_bound=12.0, peak=18.0, upper_bound=22.0)

        # WHEN
        result = FuzzyTriangleNumber.average([fn1, fn2])

        # THEN
        assert result.lower_bound == 11.0
        assert result.peak == 16.5
        assert result.upper_bound == 21.0

    def test_average_empty_list_raises_error(self):
        """Test that averaging empty list raises ValueError."""
        # WHEN/THEN
        with pytest.raises(ValueError) as exc_info:
            FuzzyTriangleNumber.average([])

        assert "Cannot average empty list of fuzzy numbers" in str(exc_info.value)


class TestFuzzyTriangleNumberEdgeCases:
    """Edge cases for extreme and boundary values."""

    def test_negative_values_allowed(self):
        """Negative values should be valid for FuzzyTriangleNumber."""
        # GIVEN
        lower = -15.0
        peak = -10.0
        upper = -5.0

        # WHEN
        fuzzy = FuzzyTriangleNumber(lower_bound=lower, peak=peak, upper_bound=upper)

        # THEN
        assert fuzzy.lower_bound == -15.0
        assert fuzzy.peak == -10.0
        assert fuzzy.upper_bound == -5.0
        assert fuzzy.centroid == -10.0

    def test_zero_values_create_degenerate_triangle(self):
        """All zeros should create valid degenerate triangle."""
        # WHEN
        fuzzy = FuzzyTriangleNumber(lower_bound=0.0, peak=0.0, upper_bound=0.0)

        # THEN
        assert fuzzy.centroid == 0.0

    def test_very_small_values_preserve_precision(self):
        """Very small values should not cause precision issues."""
        # GIVEN
        lower = 1e-10
        peak = 2e-10
        upper = 3e-10

        # WHEN
        fuzzy = FuzzyTriangleNumber(lower_bound=lower, peak=peak, upper_bound=upper)

        # THEN
        assert fuzzy.centroid == pytest.approx(2e-10, rel=1e-6)

    def test_very_large_values_no_overflow(self):
        """Large values should not cause overflow."""
        # GIVEN
        lower = 1e100
        peak = 2e100
        upper = 3e100

        # WHEN
        fuzzy = FuzzyTriangleNumber(lower_bound=lower, peak=peak, upper_bound=upper)

        # THEN
        assert fuzzy.centroid == pytest.approx(2e100, rel=1e-6)

    def test_mixed_sign_values(self):
        """Mixed positive and negative values should work correctly."""
        # GIVEN
        lower = -10.0
        peak = 0.0
        upper = 10.0

        # WHEN
        fuzzy = FuzzyTriangleNumber(lower_bound=lower, peak=peak, upper_bound=upper)

        # THEN
        assert fuzzy.centroid == 0.0

    def test_nan_rejected_at_model_level(self):
        """NaN is rejected by model validation (comparison with NaN fails)."""
        import math

        # WHEN/THEN: NaN comparison fails constraint check
        with pytest.raises(ValueError) as exc_info:
            FuzzyTriangleNumber(lower_bound=5.0, peak=math.nan, upper_bound=15.0)

        assert "lower_bound <= peak <= upper_bound" in str(exc_info.value)

    def test_infinity_not_validated_at_model_level(self):
        """Infinity passes model validation (only API schema catches it)."""
        import math

        # WHEN
        fuzzy = FuzzyTriangleNumber(lower_bound=5.0, peak=10.0, upper_bound=math.inf)

        # THEN: documents current behavior: infinity is allowed at model level
        assert fuzzy.upper_bound == math.inf
        assert fuzzy.centroid == math.inf

    def test_average_with_single_element(self):
        """Averaging single element returns that element's values."""
        # GIVEN
        fuzzy = FuzzyTriangleNumber(lower_bound=5.0, peak=10.0, upper_bound=15.0)

        # WHEN
        result = FuzzyTriangleNumber.average([fuzzy])

        # THEN
        assert result.lower_bound == 5.0
        assert result.peak == 10.0
        assert result.upper_bound == 15.0

    def test_average_many_elements(self):
        """Averaging many elements produces correct arithmetic mean."""
        # GIVEN
        numbers = [
            FuzzyTriangleNumber(lower_bound=float(i), peak=float(i + 5), upper_bound=float(i + 10))
            for i in range(100)
        ]

        # WHEN
        result = FuzzyTriangleNumber.average(numbers)

        # THEN: mean of 0..99 is 49.5
        assert result.lower_bound == pytest.approx(49.5, rel=1e-10)
        assert result.peak == pytest.approx(54.5, rel=1e-10)
        assert result.upper_bound == pytest.approx(59.5, rel=1e-10)
