"""Tests for where the labels of the three measures go on a chart."""

from itertools import pairwise, product

import pytest
from reportlab.pdfbase.pdfmetrics import stringWidth

from api.services.export.data import ReportLang
from api.services.export.fonts import FONT_SANS, register_fonts
from api.services.export.labels import get_labels
from api.services.export.measure_labels import (
    LABEL_GAP,
    LabelPlacement,
    Measure,
    place_labels,
)

_WIDTH = 440.0
# The ends of the scale sit this far inside the canvas.
_START, _END = 44.0, 396.0


def _faults(measures: dict[str, Measure], width: float) -> list[str]:
    """Say which labels lie over a line that goes higher or their own, meet one, or leave."""
    layout = place_labels(measures["mean"], measures["median"], measures["best"], width)
    places = {"mean": layout.mean, "median": layout.median, "best": layout.best}
    spans = {
        name: (places[name].left_edge(line.width), places[name].left_edge(line.width) + line.width)
        for name, line in measures.items()
    }
    found = []
    for name, (left, right) in spans.items():
        row = places[name].row
        if left < -0.01 or right > width + 0.01:
            found.append(f"{name} leaves the canvas")
        # A line begins under a centred label and under the compromise in the top row
        under = places[name].anchor == "middle" or (name == "best" and row == 0)
        if not under and left <= measures[name].x <= right:
            found.append(f"{name} lies over its own line")
        for other, (start, end) in spans.items():
            if other == name:
                continue
            if places[other].row < row and left <= measures[other].x <= right:
                found.append(f"{name} lies over the line of {other}")
            if places[other].row == row and left < end and start < right:
                found.append(f"{name} meets {other}")
    return found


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

    def test_no_label_lies_over_a_line_that_goes_higher(self):
        """Wherever the mean and the median stand, every label is clear of the higher lines."""
        # GIVEN the report's names in both languages, with and without the error at the compromise,
        # on its two plots: the strips and the wider triangle
        register_fonts()
        found = []
        for lang, scale, noted, (start, end) in product(
            ReportLang, (100, 10_000_000), (False, True), ((_START, _END), (42.0, 424.0))
        ):
            labels = get_labels(lang)
            names = (labels.legend_mean, labels.legend_median, labels.best_short)
            for first, second in product(range(41), repeat=2):
                shares = (first / 40, second / 40, (first + second) / 80)
                texts = [f"{name} {s * scale:.2f}" for name, s in zip(names, shares, strict=True)]
                if noted:
                    texts[2] += f" \u00b1 {abs(shares[0] - shares[1]) * scale / 2:.2f}"
                measures = {
                    key: Measure(start + share * (end - start), stringWidth(text, FONT_SANS, 9))
                    for key, share, text in zip(
                        ("mean", "median", "best"), shares, texts, strict=True
                    )
                }

                # WHEN they are placed on the report's canvas
                found += [f"{texts}: {fault}" for fault in _faults(measures, _WIDTH)]

        # THEN no label covers a higher line, meets another or leaves the canvas
        assert found == []

    @pytest.mark.parametrize(
        ("mean_x", "median_x", "anchor", "rows"),
        [
            pytest.param(123, 84.5, "start", (2, 0, 1), id="smaller-changed-sides"),
            pytest.param(355.5, 317, "end", (0, 2, 1), id="larger-changed-sides"),
        ],
    )
    def test_the_labels_stand_as_stairs(
        self, mean_x: float, median_x: float, anchor: str, rows: tuple[int, int, int]
    ):
        """A name that changed sides onto the compromise line goes on top, the others step down."""
        # GIVEN measures whose outer name has no room near an edge and would cover the compromise
        xs = (mean_x, median_x, (mean_x + median_x) / 2)
        measures = [Measure(x, w) for x, w in zip(xs, (100.0, 90.0, 50.0), strict=True)]

        # WHEN they are placed
        layout = place_labels(*measures, _WIDTH)

        # THEN the three stand one under another, each beside its own line on the same side
        places = (layout.mean, layout.median, layout.best)
        assert tuple(p.row for p in places) == rows
        assert layout.rows == 3
        step = LABEL_GAP if anchor == "start" else -LABEL_GAP
        assert [p.anchor for p in places] == [anchor] * 3
        assert [p.x for p in places] == pytest.approx([m.x + step for m in measures])

    def test_the_stairs_go_the_other_way_when_one_side_would_cover_a_line(self):
        """Stairs that would put a label over a higher line are not built on that side."""
        # GIVEN two names that changed sides over the compromise on a narrow canvas
        mean, median, best = Measure(48.8, 90), Measure(199.8, 100), Measure(124.3, 150)

        # WHEN they are placed
        layout = place_labels(mean, median, best, 222.0)

        # THEN the median leads, since stepping down to the right would cover the compromise
        assert (layout.median.anchor, layout.median.row) == ("end", 0)
        assert layout.median.x == pytest.approx(median.x - LABEL_GAP)
        # AND the labels moved back over their own lines are centred, so their lines begin below
        assert (layout.best.anchor, layout.best.x, layout.best.row) == ("middle", 75, 1)
        assert (layout.mean.anchor, layout.mean.x, layout.mean.row) == ("middle", 45, 2)
        assert _faults({"mean": mean, "median": median, "best": best}, 222.0) == []

    def test_a_lower_label_takes_the_other_side_of_its_line(self):
        """A step with no room on the side of the stairs stands beside its line on the other."""
        # GIVEN stairs to the left whose lowest line is too near the left edge for its label
        mean, median, best = Measure(20, 65), Measure(164, 80), Measure(92, 115)

        # WHEN they are placed
        layout = place_labels(mean, median, best, 200.0)

        # THEN its label stands on the right of the line
        assert (layout.median.anchor, layout.median.row) == ("end", 0)
        assert (layout.mean.anchor, layout.mean.row) == ("start", 2)
        assert layout.mean.x == pytest.approx(mean.x + LABEL_GAP)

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
