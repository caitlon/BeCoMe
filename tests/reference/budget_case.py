"""Budget case: "CASE STUDY - BUDGET" sheet, 22 experts, interval estimates.

Opinions come from examples/data/budget_case.txt, expected results from the workbook.
"""

from tests.reference._case_factory import create_case

BUDGET_CASE = create_case(
    case_name="Budget",
    expected_result={
        "best_compromise_lower": 33.52272727272727,
        "best_compromise_peak": 51.25,
        "best_compromise_upper": 59.31818181818182,
        "best_compromise_centroid": 48.03030303030303,
        "mean_lower": 32.04545454545455,
        "mean_peak": 52.5,
        "mean_upper": 66.13636363636364,
        "mean_centroid": 50.22727272727273,
        "median_lower": 35.0,
        "median_peak": 50.0,
        "median_upper": 52.5,
        "median_of_centroids": 45.83333333333333,
        "max_error": 2.196969696969699,
        "num_experts": 22,
    },
)
