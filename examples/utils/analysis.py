"""Analysis utilities for BeCoMe examples."""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.interpreters.agreement_level import AgreementLevel, interpret_agreement

if TYPE_CHECKING:
    from examples.utils.labels import AnalysisLabels


def calculate_agreement_level(
    max_error: float,
    scale_width: float,
    labels: AnalysisLabels | None = None,
) -> str:
    """
    Label the confidence level of a result, by the rule the application applies.

    :param max_error: Maximum error value from BeCoMe calculation
    :param scale_width: Upper bound of the scale minus its lower bound
    :param labels: Locale-specific labels. Defaults to English.
    :return: The label of the level, "high", "moderate" or "low" in English

    >>> calculate_agreement_level(0.0, 100.0)
    'high'
    >>> calculate_agreement_level(100.0, 100.0)
    'low'
    """
    if labels is None:
        from examples.utils.locales import EN_ANALYSIS

        labels = EN_ANALYSIS

    by_level = {
        AgreementLevel.HIGH: labels.high,
        AgreementLevel.MODERATE: labels.moderate,
        AgreementLevel.LOW: labels.low,
    }
    return by_level[interpret_agreement(max_error, scale_width)]
