"""Tests for where the labels of the three measures go on a chart."""

from itertools import pairwise

import pytest
from reportlab.pdfbase.pdfmetrics import stringWidth

from api.services.export.fonts import FONT_SANS, register_fonts
from api.services.export.measure_labels import (
    LABEL_GAP,
    LabelPlacement,
    Measure,
    place_labels,
)

_WIDTH = 440.0
# The ends of the scale sit this far inside the canvas.
_START, _END = 44.0, 396.0


def _side(placement: LabelPlacement, line: Measure) -> str:
    """Name the side of its line a label stands on."""
    if placement.anchor == "end" and placement.x == pytest.approx(line.x - LABEL_GAP):
        return "left"
    if placement.anchor == "start" and placement.x == pytest.approx(line.x + LABEL_GAP):
        return "right"
    return "clamped"


class TestPlaceLabels:
    """The compromise takes the top row, the mean and the median stand aside of it."""

    @pytest.mark.parametrize(
        ("mean_x", "median_x", "texts", "width", "sides", "rows"),
        [
            pytest.param(150, 300, "en", _WIDTH, ("left", "right"), (1, 1), id="far-apart"),
            pytest.param(220, 220, "en", _WIDTH, ("left", "right"), (1, 1), id="equal"),
            pytest.param(220, 220.01, "en", _WIDTH, ("left", "right"), (1, 1), id="nearly-equal"),
            pytest.param(300, 150, "en", _WIDTH, ("right", "left"), (1, 1), id="median-smaller"),
            pytest.param(_START, _START, "en", _WIDTH, ("right", "right"), (1, 2), id="at-start"),
            pytest.param(_END, _END, "en", _WIDTH, ("left", "left"), (2, 1), id="at-end"),
            pytest.param(_START, _END, "en", _WIDTH, ("right", "left"), (1, 1), id="one-each-end"),
            pytest.param(220, 220, "cs", _WIDTH, ("left", "right"), (1, 1), id="czech"),
            pytest.param(_START, _START, "cs", _WIDTH, ("right", "right"), (1, 2), id="cz-start"),
            pytest.param(220, 220, "long", _WIDTH, ("left", "right"), (1, 1), id="long-numbers"),
            pytest.param(_END, _END, "long", _WIDTH, ("left", "left"), (2, 1), id="long-end"),
            pytest.param(60, 60, "cs", 120.0, ("clamped", "clamped"), (1, 2), id="no-room"),
        ],
    )
    def test_labels_stay_apart_and_inside(
        self,
        mean_x: float,
        median_x: float,
        texts: str,
        width: float,
        sides: tuple[str, str],
        rows: tuple[int, int],
    ):
        """Each label takes its side and row, inside the canvas and clear of the others."""
        # GIVEN the three measures with labels as wide as they print
        register_fonts()
        names = {
            "en": ("Arithmetic mean 28.10", "Median 38.00", "Best 33.05"),
            "cs": ("Aritmetický průměr 28.10", "Medián 38.00", "Nejlepší 33.05 ± 4.95"),
            "long": (
                "Aritmetický průměr 1250000.00",
                "Medián 1250000.00",
                "Nejlepší 1250000.00 ± 125000.00",
            ),
        }[texts]
        xs = (mean_x, median_x, (mean_x + median_x) / 2)
        mean, median, best = (
            Measure(x, stringWidth(name, FONT_SANS, 9)) for x, name in zip(xs, names, strict=True)
        )

        # WHEN they are placed
        layout = place_labels(mean, median, best, width)

        # THEN mean and median stand on the expected side and row, below the compromise
        assert (_side(layout.mean, mean), _side(layout.median, median)) == sides
        assert (layout.mean.row, layout.median.row) == rows
        assert layout.best.row == 0
        assert layout.rows == max(rows) + 1

        # AND every label is inside the canvas, apart from any other on its row
        spans = sorted(
            (p.row, p.left_edge(m.width), p.left_edge(m.width) + m.width)
            for p, m in ((layout.mean, mean), (layout.median, median), (layout.best, best))
        )
        assert all(left >= -0.01 and right <= width + 0.01 for _, left, right in spans)
        assert all(
            first[0] != second[0] or second[1] - first[2] >= LABEL_GAP
            for first, second in pairwise(spans)
        )

    @pytest.mark.parametrize(
        ("x", "anchor", "at"), [(220, "middle", 220), (10, "start", 0), (430, "end", _WIDTH)]
    )
    def test_the_compromise_is_centred_until_an_edge_stops_it(
        self, x: float, anchor: str, at: float
    ):
        """Its label is centred on its line, and held inside the canvas near an edge."""
        # GIVEN a compromise somewhere along the canvas
        line = Measure(x, 60.0)

        # WHEN the labels are placed
        best = place_labels(line, line, line, _WIDTH).best

        # THEN it is centred, or anchored to the edge it would cross
        assert (best.anchor, best.x, best.row) == (anchor, at, 0)
