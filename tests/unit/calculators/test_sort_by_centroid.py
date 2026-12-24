"""Unit tests for BeCoMeCalculator.sort_by_centroid."""

import pytest

from tests.shared.opinions import make_opinions


@pytest.fixture
def three_experts_for_sorting():
    """Provide unsorted opinions for testing centroid sorting."""
    return make_opinions(
        (10.0, 15.0, 20.0), (1.0, 2.0, 3.0), (5.0, 10.0, 15.0), ids=["E3", "E1", "E2"]
    )


@pytest.fixture
def two_experts_for_immutability_test():
    """Provide opinions for testing sort immutability."""
    return make_opinions((10.0, 15.0, 20.0), (1.0, 2.0, 3.0), ids=["E2", "E1"])


class TestSortByCentroid:
    """Test cases for BeCoMeCalculator.sort_by_centroid."""

    def test_sorts_opinions_in_ascending_centroid_order(
        self, calculator, three_experts_for_sorting
    ):
        """
        GIVEN three opinions in unsorted order
        WHEN sort_by_centroid is called
        THEN they come back in ascending centroid order
        """
        # WHEN
        sorted_opinions = calculator.sort_by_centroid(three_experts_for_sorting)

        # THEN
        assert [op.expert_id for op in sorted_opinions] == ["E1", "E2", "E3"]
        centroids = [op.centroid for op in sorted_opinions]
        assert centroids == sorted(centroids)

    def test_returns_a_new_list_and_leaves_the_input_unchanged(
        self, calculator, two_experts_for_immutability_test
    ):
        """
        GIVEN two opinions in unsorted order
        WHEN sort_by_centroid is called
        THEN a sorted new list comes back and the input keeps its order
        """
        # GIVEN
        original_ids = [op.expert_id for op in two_experts_for_immutability_test]

        # WHEN
        sorted_opinions = calculator.sort_by_centroid(two_experts_for_immutability_test)

        # THEN
        assert [op.expert_id for op in two_experts_for_immutability_test] == original_ids
        assert [op.expert_id for op in sorted_opinions] == ["E1", "E2"]
