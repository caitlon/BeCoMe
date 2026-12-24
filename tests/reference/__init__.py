"""Reference test cases from Excel implementation.

This module contains three case studies used for validation against Excel calculations:

BUDGET_CASE:
    22 experts (even), interval estimates for COVID-19 pandemic budget support

PENDLERS_CASE:
    22 experts (even), Likert scale ratings for cross-border travel

FLOODS_CASE:
    13 experts (odd), interval estimates for flood prevention measures

Each case holds expert opinions loaded from examples/data/ and the expected results
of the Excel calculations, to verify the BeCoMe algorithm implementation.

Notation of the expected results:

Best compromise (π, φ, ξ), keys best_compromise_*:
    π = (α + ρ)/2  - lower bound
    φ = (γ + ω)/2  - peak
    ξ = (β + σ)/2  - upper bound

Arithmetic mean (α, γ, β), keys mean_*:
    the averages of all lower bounds, peaks and upper bounds

Median (ρ, ω, σ), keys median_*:
    the bounds and the peak of the middle opinion by centroid;
    with an even number of experts, the averages of the two middle opinions

max_error = |mean centroid - median centroid|/2
"""
# ignore ruff rule for mathematical symbols
# ruff: noqa: RUF002
