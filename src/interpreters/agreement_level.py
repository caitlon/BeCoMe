"""Read a compromise's max error against the width of the scale it was measured on."""

import math
from enum import StrEnum
from typing import Final

# Shares of the scale width, not of the value. Both bounds are inclusive.
HIGH_SHARE: Final = 0.05
MODERATE_SHARE: Final = 0.10


class AgreementLevel(StrEnum):
    """How closely the mean and the median of a panel landed together."""

    HIGH = "high"
    MODERATE = "moderate"
    LOW = "low"


def _within(share: float, bound: float) -> bool:
    # Float division can put a share that sits exactly on a bound in decimals a hair above it.
    return share <= bound or math.isclose(share, bound, rel_tol=1e-9)


def interpret_agreement(max_error: float, scale_width: float) -> AgreementLevel:
    """Read a max error as a confidence level on a scale of the given width.

    Max error is an absolute distance, so it is divided by the width of the scale first:
    6 is six percent of a 0-100 scale and 0.06 percent of a 0-10000 one. The level tells
    how close the mean and the median are, not whether the experts agree. A panel split
    into two camps can read high when both aggregates fall close together.

    :param max_error: Max error of the compromise, in the units of the scale.
    :param scale_width: Upper bound of the scale minus its lower bound, in the same units.
    :return: The level, with both bounds inclusive. A share within float rounding of a bound
        (relative tolerance 1e-9) counts as on it.
    :raises ValueError: If max error is negative or the width is not positive. A result
        never has a negative max error, so a negative value means that something upstream
        broke, and it would otherwise pass the first bound and read as high.
    """
    if max_error < 0:
        msg = f"max_error must not be negative, got {max_error}"
        raise ValueError(msg)
    if scale_width <= 0:
        msg = f"scale_width must be positive, got {scale_width}"
        raise ValueError(msg)
    share = max_error / scale_width
    if _within(share, HIGH_SHARE):
        return AgreementLevel.HIGH
    if _within(share, MODERATE_SHARE):
        return AgreementLevel.MODERATE
    return AgreementLevel.LOW
