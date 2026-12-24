"""Shared pytest fixtures for calculator unit tests.

This module contains fixtures used across multiple test modules in the
calculators test suite. Each fixture provides test data for the GIVEN phase
of test cases.
"""

import pytest

from tests.shared.opinions import make_opinions


@pytest.fixture
def three_experts_opinions():
    """Provide opinions from three experts with sequential fuzzy values."""
    return make_opinions((3.0, 6.0, 9.0), (6.0, 9.0, 12.0), (9.0, 12.0, 15.0))


@pytest.fixture
def single_expert_opinion():
    """Provide opinion from a single expert."""
    return make_opinions((5.0, 10.0, 15.0))


@pytest.fixture
def four_experts_even_opinions():
    """Provide opinions from four experts for even-count median tests."""
    return make_opinions((1.0, 2.0, 3.0), (4.0, 5.0, 6.0), (7.0, 8.0, 9.0), (10.0, 11.0, 12.0))
