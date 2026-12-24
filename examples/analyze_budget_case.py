"""
Detailed BeCoMe analysis of Budget case study.

Demonstrates step-by-step calculation for 22 expert interval estimates
of COVID-19 pandemic budget support.
"""

from pathlib import Path

from examples.utils.analysis import calculate_agreement_level
from examples.utils.formatting import print_header, print_section
from examples.utils.locales import EN_ANALYSIS, EN_DISPLAY, EN_FORMATTING
from examples.utils.runner import run_analysis
from src.calculators.become_calculator import BeCoMeCalculator

# The panel answered on a 0 to 100 scale.
SCALE_WIDTH = 100.0


def main() -> None:
    """
    Run detailed BeCoMe analysis for Budget case study.
    """
    calculator = BeCoMeCalculator()

    data_file = str(Path(__file__).parent / "data" / "budget_case.txt")

    ar = run_analysis(
        data_file=data_file,
        case_title="BUDGET CASE",
        display_labels=EN_DISPLAY,
        formatting_labels=EN_FORMATTING,
        calculator=calculator,
    )

    print_section("FINAL RESULT")
    result = calculator.calculate_compromise(ar.opinions)
    print(f"\n{result}")

    print_header("INTERPRETATION")

    bc = ar.best_compromise
    print(f"\nBest compromise estimate: {ar.best_compromise_centroid:.2f} billion CZK (centroid)")
    print(f"Fuzzy number: ({bc.lower_bound:.2f}, {bc.peak:.2f}, {bc.upper_bound:.2f})")
    print(f"Range: [{bc.lower_bound:.2f}, {bc.upper_bound:.2f}] billion CZK")
    print(f"Precision indicator (Δmax): {ar.max_error:.2f}")

    confidence = calculate_agreement_level(ar.max_error, SCALE_WIDTH, labels=EN_ANALYSIS)
    print(f"Confidence: {confidence.upper()}")

    print(
        f"\nThe result suggests that approximately {ar.best_compromise_centroid:.2f} billion CZK"
        f"\nof budget support is the best compromise among all experts."
    )


if __name__ == "__main__":
    main()
