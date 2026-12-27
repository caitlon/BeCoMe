"""Integration tests for BeCoMe with Excel reference data."""

import pytest

from tests.reference.budget_case import BUDGET_CASE
from tests.reference.floods_case import FLOODS_CASE
from tests.reference.pendlers_case import PENDLERS_CASE

TOLERANCE = 0.001


class TestExcelIntegration:
    """Integration tests comparing BeCoMe calculations with Excel reference data."""

    @pytest.mark.parametrize(
        "case_name,case_data",
        [
            ("BUDGET", BUDGET_CASE),
            ("FLOODS", FLOODS_CASE),
            ("PENDLERS", PENDLERS_CASE),
        ],
    )
    def test_excel_reference_cases(self, calculator, case_name: str, case_data: dict):
        """Test all Excel reference cases with full validation."""
        # GIVEN
        expected = case_data["expected_result"]

        # WHEN
        result = calculator.calculate_compromise(case_data["opinions"])

        # THEN
        for aggregate, prefix, centroid_key in (
            (result.best_compromise, "best_compromise", "best_compromise_centroid"),
            (result.arithmetic_mean, "mean", "mean_centroid"),
            (result.median, "median", "median_of_centroids"),
        ):
            for component, value in (
                ("lower", aggregate.lower_bound),
                ("peak", aggregate.peak),
                ("upper", aggregate.upper_bound),
            ):
                key = f"{prefix}_{component}"
                assert abs(value - expected[key]) < TOLERANCE, (
                    f"{case_name}: {key} is {value}, expected {expected[key]}"
                )
            assert abs(aggregate.centroid - expected[centroid_key]) < TOLERANCE, (
                f"{case_name}: {centroid_key} is {aggregate.centroid}, "
                f"expected {expected[centroid_key]}"
            )

        assert abs(result.max_error - expected["max_error"]) < TOLERANCE, (
            f"{case_name}: max_error is {result.max_error}, expected {expected['max_error']}"
        )
        assert result.num_experts == expected["num_experts"], (
            f"{case_name}: num_experts is {result.num_experts}, expected {expected['num_experts']}"
        )
