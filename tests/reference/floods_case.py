"""Floods case: "CASE STUDY 3 - FLOODS" sheet, 13 experts, interval estimates.

Opinions come from examples/data/floods_case.txt, expected results from the workbook.
"""

from tests.reference._case_factory import create_case

FLOODS_CASE = create_case(
    case_name="Floods",
    expected_result={
        "best_compromise_lower": 11.538461538461538,
        "best_compromise_peak": 14.192307692307692,
        "best_compromise_upper": 17.192307692307693,
        "best_compromise_centroid": 14.307692307692307,
        "mean_lower": 17.076923076923077,
        "mean_peak": 20.384615384615383,
        "mean_upper": 23.384615384615383,
        "mean_centroid": 20.28205128205128,
        "median_lower": 6.0,
        "median_peak": 8.0,
        "median_upper": 11.0,
        "median_of_centroids": 8.333333333333334,
        "max_error": 5.974358974358974,
        "num_experts": 13,
    },
)
