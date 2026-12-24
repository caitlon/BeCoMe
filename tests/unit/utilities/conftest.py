"""Shared pytest fixtures for utilities tests."""

import pytest

from src.models.expert_opinion import ExpertOpinion
from tests.shared.opinions import make_opinions


@pytest.fixture
def sample_three_opinions() -> list[ExpertOpinion]:
    """Provide standard 3-expert opinions for display tests."""
    return make_opinions((10.0, 20.0, 30.0), (15.0, 25.0, 35.0), (20.0, 30.0, 40.0))


@pytest.fixture
def opinions_factory():
    """Factory fixture to create opinions with varying counts and types.

    :return: Callable that creates list of ExpertOpinion based on parameters
    """

    def _create_opinions(num_experts: int, is_likert: bool = False) -> list[ExpertOpinion]:
        """Create expert opinions with specified count and type.

        :param num_experts: Number of expert opinions to create
        :param is_likert: If True, create Likert scale opinions
        :return: List of ExpertOpinion objects
        """
        if is_likert:
            values = [25.0 * (i + 1) for i in range(num_experts)]
            return make_opinions(*((v, v, v) for v in values))
        else:
            return make_opinions(
                *((10.0 * (i + 1), 20.0 * (i + 1), 30.0 * (i + 1)) for i in range(num_experts))
            )

    return _create_opinions
