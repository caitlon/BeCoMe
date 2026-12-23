"""BeCoMe calculation schemas."""

from datetime import datetime
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from api.schemas.validators import validate_fuzzy_constraints
from src.models.fuzzy_number import FuzzyTriangleNumber, triangular_centroid


class ExpertInput(BaseModel):
    """Single expert opinion input."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=200, description="Expert name or identifier")
    lower: float = Field(..., description="Lower bound (pessimistic estimate)")
    peak: float = Field(..., description="Peak value (most preferred)")
    upper: float = Field(..., description="Upper bound (optimistic estimate)")

    @model_validator(mode="after")
    def validate_fuzzy(self) -> Self:
        """Validate fuzzy number constraints."""
        validate_fuzzy_constraints(self.lower, self.peak, self.upper)
        return self


class CalculateRequest(BaseModel):
    """Request body for calculation endpoint."""

    model_config = ConfigDict(extra="forbid")

    experts: list[ExpertInput] = Field(
        ..., min_length=1, max_length=1000, description="List of expert opinions"
    )


class FuzzyNumberOutput(BaseModel):
    """Fuzzy triangular number in response.

    Used for both stateless calculation endpoint and project results.
    """

    lower: float
    peak: float
    upper: float
    centroid: float

    @classmethod
    def from_domain(cls, fuzzy: FuzzyTriangleNumber) -> "FuzzyNumberOutput":
        """Create from domain FuzzyTriangleNumber."""
        return cls(
            lower=fuzzy.lower_bound,
            peak=fuzzy.peak,
            upper=fuzzy.upper_bound,
            centroid=fuzzy.centroid,
        )

    @classmethod
    def from_bounds(cls, lower: float, peak: float, upper: float) -> "FuzzyNumberOutput":
        """Create from raw triangular bounds, computing the centroid.

        :param lower: Lower bound (pessimistic estimate).
        :param peak: Peak value (most preferred).
        :param upper: Upper bound (optimistic estimate).
        :return: FuzzyNumberOutput with the centroid computed from the bounds.
        """
        return cls(
            lower=lower,
            peak=peak,
            upper=upper,
            centroid=triangular_centroid(lower, peak, upper),
        )


class CalculateResponse(BaseModel):
    """Response from calculation endpoint."""

    best_compromise: FuzzyNumberOutput
    arithmetic_mean: FuzzyNumberOutput
    median: FuzzyNumberOutput
    max_error: float
    num_experts: int


class AgreementLevel(StrEnum):
    """How closely the mean and the median of a panel landed together."""

    HIGH = "high"
    MODERATE = "moderate"
    LOW = "low"


class CalculationResultResponse(CalculateResponse):
    """BeCoMe calculation result for a project.

    Extends CalculateResponse with the agreement reading, the Likert interpretation
    and the timestamp. Both readings are derived on every read rather than stored;
    see :mod:`api.services.agreement_level` for why.
    """

    agreement_level: AgreementLevel
    likert_value: int | None = Field(None, ge=0, le=100)
    likert_decision: str | None = None
    likert_recommendation: str | None = None
    calculated_at: datetime
