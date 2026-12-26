"""Tests for the sentences that say how a project's opinions lie on its scale."""

import re

import pytest

from api.assistant.agent.checks import find_ungrounded_numbers
from api.assistant.agent.opinion_spread import describe_spread

CLOSE = [48.0, 49.0, 50.0, 50.0, 51.0, 52.0, 53.0]
EVEN = [10.0, 22.0, 35.0, 48.0, 60.0, 74.0, 90.0]
TWO_GROUPS = [38.0, 40.0, 41.0, 42.0, 59.0, 60.0, 61.0]
ONE_ASIDE = [27.0, 29.0, 30.0, 31.0, 82.0]
THREE_GROUPS = [30.0, 34.0, 37.0, 98.0, 101.0, 105.0, 168.0, 173.0]
FOUR_GROUPS = [1.0, 2.0, 31.0, 32.0, 61.0, 62.0, 91.0, 92.0]


class TestDescribeSpread:
    """What the sentences say for each kind of list."""

    @pytest.mark.parametrize(
        ("centroids", "width", "text"),
        [
            (
                CLOSE,
                100.0,
                "The 7 opinions lie from 48.00 to 53.00, a distance of 5.00, which is 5.00 % of "
                "the scale width. "
                "No separate groups can be named: the widest gap between neighbours is 1.00.",
            ),
            (
                EVEN,
                100.0,
                "The 7 opinions lie from 10.00 to 90.00, a distance of 80.00, which is 80.00 % of "
                "the scale width. "
                "No separate groups can be named: the widest gap between neighbours is 16.00.",
            ),
            (
                [3.0, 3.1, 3.3, 3.6],
                10.0,
                "The 4 opinions lie from 3.00 to 3.60, a distance of 0.60, which is 6.00 % of the "
                "scale width. "
                "No separate groups can be named: the widest gap between neighbours is 0.30.",
            ),
            (
                TWO_GROUPS,
                100.0,
                "The opinions fall into 2 groups: 4 from 38.00 to 42.00 and 3 from 59.00 to "
                "61.00. The gap between them is 17.00.",
            ),
            (
                ONE_ASIDE,
                100.0,
                "The opinions fall into 2 groups: 4 from 27.00 to 31.00 and 1 at 82.00. "
                "The gap between them is 51.00.",
            ),
            (
                THREE_GROUPS,
                200.0,
                "The opinions fall into 3 groups: 3 from 30.00 to 37.00, 3 from 98.00 to 105.00 "
                "and 2 from 168.00 to 173.00. The gaps between them are 61.00 and 63.00.",
            ),
            (
                FOUR_GROUPS,
                100.0,
                "The opinions fall into 4 groups: 2 from 1.00 to 2.00, 2 from 31.00 to 32.00, "
                "2 from 61.00 to 62.00 and 2 from 91.00 to 92.00. The gaps between them are "
                "29.00, 29.00 and 29.00.",
            ),
            (
                [180.0, 310.0],
                500.0,
                "The two opinions are 130.00 apart, which is 26.00 % of the scale width.",
            ),
        ],
        ids=[
            "close",
            "even",
            "narrow-scale",
            "two",
            "one-aside",
            "three",
            "four",
            "two-experts",
        ],
    )
    def test_says_how_the_opinions_lie(self, centroids, width, text):
        """
        GIVEN the centroids of a project, sorted
        WHEN their spread is described
        THEN the sentences name the groups, or say that none can be named and how far they reach
        """
        assert describe_spread(centroids, width)[0] == text

    @pytest.mark.parametrize("centroids", [[], [42.0]], ids=["none", "one"])
    def test_fewer_than_two_opinions_have_no_spread(self, centroids):
        """
        GIVEN no opinion or a single one
        WHEN the spread is described
        THEN there is no text and no number
        """
        assert describe_spread(centroids, 100.0) == ("", [])

    @pytest.mark.parametrize(
        ("centroids", "grouped"),
        [
            ([10.0, 11.0, 26.0, 27.0], True),
            ([4 / 3, 4 / 3, 49 / 3, 49 / 3], True),
            ([10.0, 11.0, 25.75, 26.75], False),
            ([10.0, 20.0, 40.0, 50.0], True),
            ([0.0, 23 / 3, 23.0], True),
            ([10.0, 20.25, 40.25, 50.0], False),
            ([10.0, 12.0, 60.0], True),
            ([10.0, 50.0, 90.0], False),
            ([10.0, 50.0, 51.0, 90.0], False),
            ([50.0, 50.0, 50.0], False),
        ],
        ids=[
            "at-the-share",
            "at-the-share-in-thirds",
            "below-the-share",
            "at-twice",
            "at-twice-in-thirds",
            "below-twice",
            "three-experts-one-aside",
            "three-experts-even",
            "most-gaps-wide",
            "all-equal",
        ],
    )
    def test_a_gap_stands_out_from_a_share_of_the_scale_and_twice_the_others(
        self, centroids, grouped
    ):
        """
        GIVEN lists at the edges of the rule, on a scale 100 wide
        WHEN their spread is described
        THEN a gap splits them from 15 percent of the scale on, when it is at least twice the
             widest of the other gaps and no more than half of the gaps are that wide
        """
        assert ("The opinions fall into" in describe_spread(centroids, 100.0)[0]) is grouped

    def test_the_same_gap_does_not_stand_out_on_a_wider_scale(self):
        """
        GIVEN a list that falls into two groups on a scale 100 wide
        WHEN the scale is 1000 wide
        THEN no groups are named
        """
        assert "No separate groups can be named" in describe_spread(TWO_GROUPS, 1000.0)[0]


class TestSpreadValues:
    """The numbers handed to the number check are those of the sentences, no more and no fewer."""

    @pytest.mark.parametrize(
        ("centroids", "width"),
        [
            (CLOSE, 100.0),
            (EVEN, 100.0),
            ([3.0, 3.1, 3.3, 3.6], 10.0),
            (TWO_GROUPS, 100.0),
            (ONE_ASIDE, 100.0),
            (THREE_GROUPS, 200.0),
            ([180.0, 310.0], 500.0),
            ([-40.0, -39.0, -5.5, -5.0], 100.0),
        ],
        ids=[
            "close",
            "even",
            "narrow-scale",
            "two",
            "one-aside",
            "three",
            "two-experts",
            "below-zero",
        ],
    )
    def test_lists_exactly_the_numbers_of_the_text(self, centroids, width):
        """
        GIVEN the description of a spread
        WHEN the numbers are read out of its text
        THEN they are the listed values
        """
        text, values = describe_spread(centroids, width)

        assert values
        assert set(values) == set(re.findall(r"-?\d+(?:\.\d+)?", text))

    def test_an_answer_may_repeat_the_text_but_not_invent_a_gap(self):
        """
        GIVEN the values of a list that falls into two groups
        WHEN one answer repeats them and another names a gap that is not there
        THEN only the invented number is reported
        """
        text, values = describe_spread(TWO_GROUPS, 100.0)

        assert find_ungrounded_numbers(text, values) == []
        assert find_ungrounded_numbers("The gap is 18.50.", values) == ["18.50"]
