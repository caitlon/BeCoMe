"""BeCoMe calculation schemas."""

from typing import TYPE_CHECKING, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from api.schemas.validators import validate_fuzzy_constraints
from src.interpreters.agreement_level import AgreementLevel
from src.interpreters.likert_interpreter import LikertDecision
from src.models.fuzzy_number import FuzzyTriangleNumber, triangular_centroid

if TYPE_CHECKING:
    from api.db.models import CalculationResult


class ExpertInput(BaseModel):
    """Single expert opinion input."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=200, description="Expert name or identifier")
    lower: float = Field(..., description="Lowest value the expert still finds plausible")
    peak: float = Field(..., description="The expert's best guess")
    upper: float = Field(..., description="Highest value the expert still finds plausible")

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

        :param lower: Lower bound.
        :param peak: Peak value.
        :param upper: Upper bound.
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


class CalculationResultResponse(CalculateResponse):
    """BeCoMe calculation result for a project.

    Extends CalculateResponse with the agreement reading, the Likert interpretation
    and the timestamp. Both readings are derived on every read rather than stored;
    see :mod:`api.services.agreement_level` for why.
    """

    agreement_level: AgreementLevel
    likert_value: int | None = Field(None, ge=0, le=100)
    likert_upper_value: int | None = Field(
        None,
        ge=0,
        le=100,
        description="The step above likert_value when the result lies exactly between the two",
    )
    likert_decision: str | None = None
    likert_recommendation: str | None = Field(
        default=None,
        deprecated=True,
        description="Always null. Kept for clients that read the field",
    )
    calculated_at: AwareDatetime = Field(..., description="Since when these numbers hold")

    @classmethod
    def from_model(
        cls,
        result: "CalculationResult",
        *,
        agreement_level: AgreementLevel,
        verdict: LikertDecision | None,
    ) -> "CalculationResultResponse":
        """Create response from a stored calculation and the readings derived from it.

        :param result: CalculationResult database model
        :param agreement_level: Agreement reading of the result's maximum error
        :param verdict: Likert verdict, or None when the project is not on an agreement scale
        :return: CalculationResultResponse instance, with the ``likert_*`` fields null
            when there is no verdict
        """
        return cls(
            agreement_level=agreement_level,
            best_compromise=FuzzyNumberOutput.from_bounds(
                result.best_compromise_lower,
                result.best_compromise_peak,
                result.best_compromise_upper,
            ),
            arithmetic_mean=FuzzyNumberOutput.from_bounds(
                result.arithmetic_mean_lower,
                result.arithmetic_mean_peak,
                result.arithmetic_mean_upper,
            ),
            median=FuzzyNumberOutput.from_bounds(
                result.median_lower,
                result.median_peak,
                result.median_upper,
            ),
            max_error=result.max_error,
            num_experts=result.num_experts,
            likert_value=verdict.likert_value if verdict else None,
            likert_upper_value=verdict.upper_value if verdict else None,
            likert_decision=verdict.decision_text if verdict else None,
            calculated_at=result.calculated_at,
        )
