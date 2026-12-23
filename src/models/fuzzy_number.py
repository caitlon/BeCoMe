"""Fuzzy number representations."""

import statistics
from dataclasses import dataclass


def triangular_centroid(lower_bound: float, peak: float, upper_bound: float) -> float:
    """
    Centroid of a triangular fuzzy number from its three vertices.

    The centroid (center of gravity) is the arithmetic mean of the lower
    bound, peak, and upper bound. Shared by the domain value object and the
    API response schemas so the formula lives in exactly one place.

    Formula (from article, equation 9):
        Gx = (A + C + B) / 3

    :param lower_bound: Minimum value (pessimistic estimate)
    :param peak: Most likely value
    :param upper_bound: Maximum value (optimistic estimate)
    :return: The centroid value as a float

    >>> triangular_centroid(5.0, 10.0, 15.0)
    10.0
    """
    return (lower_bound + peak + upper_bound) / 3.0


@dataclass(frozen=True, slots=True)
class FuzzyTriangleNumber:
    """
    Immutable fuzzy triangular number.

    A fuzzy triangular number is defined by:
    - lower_bound (A): the minimum possible value
    - peak (C): the most likely value
    - upper_bound (B): the maximum possible value

    Constraint: lower_bound <= peak <= upper_bound

    :ivar lower_bound: Minimum value of the fuzzy number
    :ivar peak: Most likely value of the fuzzy number
    :ivar upper_bound: Maximum value of the fuzzy number
    :ivar centroid: Center of gravity of the fuzzy number (computed property)
    :raises ValueError: If the constraint lower_bound <= peak <= upper_bound is violated
    """

    lower_bound: float
    peak: float
    upper_bound: float

    def __post_init__(self) -> None:
        """Reject bounds that are out of order."""
        if not (self.lower_bound <= self.peak <= self.upper_bound):
            raise ValueError(
                f"Invalid fuzzy triangular number: must satisfy "
                f"lower_bound <= peak <= upper_bound. "
                f"Got: lower_bound={self.lower_bound}, peak={self.peak}, "
                f"upper_bound={self.upper_bound}"
            )

    @property
    def centroid(self) -> float:
        """
        Centroid of the fuzzy triangular number.

        The centroid is the x-coordinate of the center of mass of the triangle,
        calculated as the arithmetic mean of the three characteristic values.

        Formula (from article, equation 9):
            Gx = (A + C + B) / 3

        :return: The centroid value as a float

        >>> fuzzy = FuzzyTriangleNumber(lower_bound=5.0, peak=10.0, upper_bound=15.0)
        >>> fuzzy.centroid
        10.0
        """
        return triangular_centroid(self.lower_bound, self.peak, self.upper_bound)

    @staticmethod
    def average(fuzzy_numbers: list["FuzzyTriangleNumber"]) -> "FuzzyTriangleNumber":
        """
        Calculate average of multiple fuzzy triangular numbers.

        Each component (lower_bound, peak, upper_bound) is averaged independently.

        :param fuzzy_numbers: List of fuzzy numbers to average (must not be empty)
        :return: New FuzzyTriangleNumber with averaged components
        :raises ValueError: If fuzzy_numbers list is empty

        >>> fn1 = FuzzyTriangleNumber(10, 15, 20)
        >>> fn2 = FuzzyTriangleNumber(12, 18, 22)
        >>> avg = FuzzyTriangleNumber.average([fn1, fn2])
        >>> print(avg)
        (11.00, 16.50, 21.00)
        """
        if not fuzzy_numbers:
            raise ValueError("Cannot average empty list of fuzzy numbers")

        avg_lower = statistics.mean(fn.lower_bound for fn in fuzzy_numbers)
        avg_peak = statistics.mean(fn.peak for fn in fuzzy_numbers)
        avg_upper = statistics.mean(fn.upper_bound for fn in fuzzy_numbers)

        return FuzzyTriangleNumber(
            lower_bound=avg_lower,
            peak=avg_peak,
            upper_bound=avg_upper,
        )

    def __str__(self) -> str:
        """Return human-readable string representation."""
        return f"({self.lower_bound:.2f}, {self.peak:.2f}, {self.upper_bound:.2f})"
