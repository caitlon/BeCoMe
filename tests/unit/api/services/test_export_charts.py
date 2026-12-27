"""Tests for the three chart views the report draws.

The page offers Landscape, Triangle and Centroid, and opens on Landscape. The
report used to carry Triangle alone -- the second tab -- so it showed a view the
reader had probably not been looking at.
"""

from dataclasses import replace
from datetime import UTC, datetime
from itertools import combinations, product

import pytest
from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String
from reportlab.pdfbase.pdfmetrics import stringWidth

from api.services.export.data import (
    FuzzyTriple,
    OpinionRow,
    ReportLang,
    ResultExportData,
)
from api.services.export.fonts import FONT_MONO
from api.services.export.fuzzy_chart import (
    build_centroid_chart,
    build_landscape_chart,
    build_triangle_chart,
)
from api.services.export.labels import get_labels
from api.services.export.renderers import PdfResultRenderer
from api.services.export.theme import ReportTheme, get_palette
from src.interpreters.agreement_level import AgreementLevel


def _data(opinion_count: int = 5) -> ResultExportData:
    """Build a result with a given number of expert opinions."""
    opinions = tuple(
        OpinionRow(f"Expert {i}", "Analyst", 10.0 + i, 14.0 + i, 18.0 + i)
        for i in range(opinion_count)
    )
    return ResultExportData(
        project_name="Flood prevention",
        project_description=None,
        scale_min=0.0,
        scale_max=100.0,
        scale_unit="%",
        generated_at=datetime(2026, 9, 9, tzinfo=UTC),
        num_experts=opinion_count,
        max_error=5.97,
        agreement=AgreementLevel.MODERATE,
        best_compromise=FuzzyTriple(11.54, 14.19, 17.19),
        arithmetic_mean=FuzzyTriple(10.0, 13.0, 16.0),
        median=FuzzyTriple(12.0, 15.0, 18.0),
        likert_value=None,
        opinions=opinions,
    )


def _shapes(drawing: Drawing, kind: type) -> list:
    """Return every shape of one kind in a drawing."""
    return [shape for shape in drawing.contents if isinstance(shape, kind)]


def _dots(drawing: Drawing) -> list:
    """Return the circles on a strip's axis, leaving out the key under it."""
    circles = _shapes(drawing, Circle)
    key_height = min(circle.cy for circle in circles)
    return [circle for circle in circles if circle.cy > key_height]


_BUILDERS = [build_landscape_chart, build_triangle_chart, build_centroid_chart]

# Scale bounds, then where the mean and the median stand on that scale.
_CASES = {
    "far-apart": (0.0, 100.0, 20.0, 70.0),
    "equal": (0.0, 100.0, 40.0, 40.0),
    "nearly-equal": (0.0, 100.0, 40.0, 40.01),
    "median-smaller": (0.0, 100.0, 70.0, 20.0),
    "at-start": (0.0, 100.0, 0.0, 0.0),
    "at-end": (0.0, 100.0, 100.0, 100.0),
    "one-each-end": (0.0, 100.0, 0.0, 100.0),
    "low-spread": (0.0, 100.0, 0.0, 20.0),
    "high-spread": (0.0, 100.0, 80.0, 100.0),
    "long-numbers": (0.0, 2_000_000.0, 1_250_000.0, 1_250_000.0),
    "millions-at-start": (0.0, 10_000_000.0, 0.0, 0.0),
    "millions-at-end": (0.0, 10_000_000.0, 10_000_000.0, 10_000_000.0),
    "signed-at-start": (-1_000_000.0, 1_000_000.0, -1_000_000.0, -1_000_000.0),
    "signed-at-end": (-1_000_000.0, 1_000_000.0, 1_000_000.0, 1_000_000.0),
}


def _case(name: str) -> ResultExportData:
    """Build a result whose measures stand where a named case puts them."""
    scale_min, scale_max, mean, median = _CASES[name]
    best = (mean + median) / 2
    return replace(
        _data(),
        scale_min=scale_min,
        scale_max=scale_max,
        max_error=abs(mean - median) / 2,
        arithmetic_mean=FuzzyTriple(mean, mean, mean),
        median=FuzzyTriple(median, median, median),
        best_compromise=FuzzyTriple(best, best, best),
        opinions=tuple(OpinionRow("E", "A", v, v, v) for v in (mean, median)),
    )


def _extent(shape) -> tuple[float, float, float, float]:
    """Return the left, bottom, right and top of one shape."""
    if isinstance(shape, Circle):
        return shape.cx - shape.r, shape.cy - shape.r, shape.cx + shape.r, shape.cy + shape.r
    if isinstance(shape, Rect):
        return shape.x, shape.y, shape.x + shape.width, shape.y + shape.height
    if isinstance(shape, String):
        width = stringWidth(shape.text, shape.fontName, shape.fontSize)
        left = shape.x - {"start": 0.0, "middle": width / 2, "end": width}[shape.textAnchor]
        return left, shape.y, left + width, shape.y + shape.fontSize
    points = (
        shape.points if isinstance(shape, PolyLine) else [shape.x1, shape.y1, shape.x2, shape.y2]
    )
    return min(points[::2]), min(points[1::2]), max(points[::2]), max(points[1::2])


def _assert_inside(drawing: Drawing) -> None:
    """Assert that every shape lies within the canvas."""
    for shape in drawing.contents:
        left, bottom, right, top = _extent(shape)
        assert left >= -0.01 and right <= drawing.width + 0.01, f"{shape.__dict__}"
        assert bottom >= -0.01 and top <= drawing.height + 0.01, f"{shape.__dict__}"


def _measure_labels(drawing: Drawing, labels) -> list[String]:
    """Return the labels of the mean, the median and the compromise, in that order."""
    names = (labels.legend_mean, labels.legend_median, labels.best_short)
    return [
        next(s for s in _shapes(drawing, String) if s.text.startswith(f"{name} ")) for name in names
    ]


# A mean's name too wide to stand beside its line, so that the compromise line runs through it.
_WIDE_MEAN = "Arithmetic mean of every opinion that the experts of this project have given"


def _measure_colors(palette) -> tuple:
    """Return the colours of the mean, the median and the compromise, in that order."""
    return palette.chart_mean, palette.chart_median, palette.foreground


class TestLandscapeChart:
    """One axis, a dot per expert, and the three aggregates marked on it."""

    @pytest.mark.parametrize("count", [1, 5, 13])
    def test_it_draws_one_dot_per_expert(self, count: int):
        """Every opinion gets a dot, however many there are."""
        # GIVEN a panel of a given size
        palette = get_palette(ReportTheme.LIGHT)

        # WHEN the landscape is built
        drawing = build_landscape_chart(_data(count), get_labels(ReportLang.EN), palette)

        # THEN there is a dot for each opinion, plus the compromise marker
        assert len(_dots(drawing)) == count + 1

    def test_the_compromise_marker_sits_at_its_centroid(self):
        """The marker's x is the compromise centroid mapped onto the axis."""
        # GIVEN a result
        data = _data()
        palette = get_palette(ReportTheme.LIGHT)

        # WHEN the landscape is built
        drawing = build_landscape_chart(data, get_labels(ReportLang.EN), palette)

        # THEN the largest circle -- the compromise -- is where the value maps
        marker = max(_shapes(drawing, Circle), key=lambda c: c.r)
        share = (data.best_compromise.centroid - data.scale_min) / (data.scale_max - data.scale_min)
        assert marker.cx == pytest.approx(drawing.width * 0.1 + share * drawing.width * 0.8, abs=1)


class TestCentroidChart:
    """One dot per opinion centroid, with the three aggregates as lines."""

    def test_it_draws_one_dot_per_opinion(self):
        """Every expert's centroid is a dot."""
        # GIVEN a panel of seven
        # WHEN the centroid view is built
        drawing = build_centroid_chart(
            _data(7), get_labels(ReportLang.EN), palette=get_palette(ReportTheme.LIGHT)
        )

        # THEN each opinion is represented
        assert len(_dots(drawing)) == 7


class TestAllThreeViewsAreInTheReport:
    """The report carries what the page carries, in the page's order."""

    def test_the_story_holds_three_charts_landscape_first(self):
        """Landscape leads, because that is the tab the page opens on."""
        # GIVEN a rendered story
        renderer = PdfResultRenderer(get_palette(ReportTheme.LIGHT))

        # WHEN its drawings are collected
        story = renderer._story(_data(), get_labels(ReportLang.EN))
        drawings = [f for f in story if isinstance(f, Drawing)]

        # THEN there are three, and the first has a dot per expert
        assert len(drawings) == 3
        assert len(_dots(drawings[0])) == len(_data().opinions) + 1
        assert _shapes(drawings[1], PolyLine), "the second view is the triangle"


class TestTheMeasuresReadWithoutColour:
    """Line style and a label beside each line say what colour alone used to."""

    @pytest.mark.parametrize("build", _BUILDERS)
    def test_each_measure_has_its_own_dash_or_width(self, build):
        """The mean is dashed, the median dotted and the compromise solid and heavier."""
        # GIVEN a result
        palette = get_palette(ReportTheme.LIGHT)

        # WHEN a view is built
        drawing = build(_data(), get_labels(ReportLang.EN), palette)

        # THEN every line of one measure carries its dash, whatever the colour
        lines = _shapes(drawing, Line) + _shapes(drawing, PolyLine)
        dashes = [
            {tuple(s.strokeDashArray or ()) for s in lines if s.strokeColor == colour}
            for colour in _measure_colors(palette)
        ]
        assert dashes == [{(6, 3)}, {(1.5, 3)}, {()}]

        # AND the compromise is the heaviest
        widths = [
            max(s.strokeWidth for s in lines if s.strokeColor == colour)
            for colour in _measure_colors(palette)
        ]
        assert widths[2] > max(widths[:2])

    @pytest.mark.parametrize("lang", list(ReportLang))
    @pytest.mark.parametrize("build", _BUILDERS)
    def test_each_line_carries_its_name_and_value(self, build, lang: ReportLang):
        """The labels give the centroid to two decimals."""
        # GIVEN a result
        data = _data()
        labels = get_labels(lang)

        # WHEN a view is built
        drawing = build(data, labels, get_palette(ReportTheme.LIGHT))

        # THEN each measure is named with its value
        mean, median, best = (label.text for label in _measure_labels(drawing, labels))
        assert mean == f"{labels.legend_mean} {data.arithmetic_mean.centroid:.2f}"
        assert median == f"{labels.legend_median} {data.median.centroid:.2f}"
        caption = f"{labels.best_short} {data.best_compromise.centroid:.2f}"
        if build is build_landscape_chart:
            caption = f"{caption} \u00b1 {data.max_error:.2f}"
        assert best == caption

    @pytest.mark.parametrize("case", list(_CASES))
    @pytest.mark.parametrize("build", _BUILDERS)
    def test_each_line_reaches_the_row_of_its_own_label(self, build, case: str):
        """Each line ends beside its label, or under it where the compromise has the top row."""
        # GIVEN a result
        labels = get_labels(ReportLang.EN)
        palette = get_palette(ReportTheme.LIGHT)

        # WHEN a view is built
        drawing = build(_case(case), labels, palette)

        # THEN each line ends level with the text of its row
        lines = [
            next(s for s in _shapes(drawing, Line) if s.strokeColor == colour)
            for colour in _measure_colors(palette)
        ]
        tops = [line.y2 for line in lines]
        mean, median, best = _measure_labels(drawing, labels)
        assert mean.y < tops[0] <= mean.y + mean.fontSize
        assert median.y < tops[1] <= median.y + median.fontSize
        start, _, end, _ = _extent(best)
        if start <= lines[2].x1 <= end:
            assert tops[2] < best.y
        else:
            assert best.y < tops[2] <= best.y + best.fontSize
            assert min(abs(lines[2].x1 - start), abs(lines[2].x1 - end)) <= 5.01

        # AND it stands right beside its own label, in ink that shows on the page
        for line, label in zip(lines[:2], (mean, median), strict=True):
            left, _, right, _ = _extent(label)
            assert min(abs(line.x1 - left), abs(line.x1 - right)) <= 5.01
        inks = [label.fillColor for label in (mean, median, best)]
        assert inks == [palette.subtitle, palette.subtitle, palette.foreground]

    @pytest.mark.parametrize("case", ["low-spread", "high-spread"])
    @pytest.mark.parametrize("build", _BUILDERS[:2])
    def test_the_compromise_line_ends_beside_its_name_near_an_end(self, build, case: str):
        """Where the outer name would cover its line, the compromise's name steps down beside it."""
        # GIVEN measures near an end of the scale
        labels = get_labels(ReportLang.EN)
        palette = get_palette(ReportTheme.LIGHT)

        # WHEN a view is built
        drawing = build(_case(case), labels, palette)

        # THEN the compromise line ends level with its name, right beside it
        line = next(s for s in _shapes(drawing, Line) if s.strokeColor == palette.foreground)
        best = _measure_labels(drawing, labels)[2]
        left, _, right, _ = _extent(best)
        assert best.y < line.y2 <= best.y + best.fontSize
        assert min(abs(line.x1 - left), abs(line.x1 - right)) == pytest.approx(5)

    @pytest.mark.parametrize("build", _BUILDERS[:2])
    def test_a_line_ends_under_a_name_that_is_centred_over_it(self, build):
        """A step with room on neither side of its line stands on top of it."""
        # GIVEN stairs whose lowest name is too wide to stand beside its line
        labels = replace(get_labels(ReportLang.EN), legend_mean=_WIDE_MEAN)
        palette = get_palette(ReportTheme.LIGHT)

        # WHEN a view is built
        drawing = build(_case("high-spread"), labels, palette)

        # THEN the name is centred, and its line ends below the text
        mean = _measure_labels(drawing, labels)[0]
        line = next(s for s in _shapes(drawing, Line) if s.strokeColor == palette.chart_mean)
        left, _, right, _ = _extent(mean)
        assert mean.textAnchor == "middle"
        assert left <= line.x1 <= right
        assert line.y2 < mean.y

    @pytest.mark.parametrize(
        ("build", "field"),
        [(build_landscape_chart, "col_expert"), (build_centroid_chart, "col_centroid")],
    )
    def test_a_strip_says_what_its_dots_are(self, build, field: str):
        """The key under the axis names the dots, which are dark enough to see."""
        # GIVEN a strip chart
        labels = get_labels(ReportLang.CS)
        drawing = build(_data(), labels, get_palette(ReportTheme.LIGHT))

        # THEN its lowest text is the name of a dot, and dots keep most of their colour
        lowest = min(_shapes(drawing, String), key=lambda text: text.y)
        assert lowest.text == getattr(labels, field)
        assert (
            min(
                1 if dot.fillOpacity is None else dot.fillOpacity
                for dot in _shapes(drawing, Circle)
            )
            >= 0.7
        )

    @pytest.mark.parametrize("build", _BUILDERS[:2])
    def test_a_label_crossed_by_a_line_stands_on_the_background(self, build):
        """A patch of the page colour goes under the text and over the line."""
        # GIVEN a compromise line that runs through a mean's label with no room beside its line
        labels = replace(get_labels(ReportLang.CS), legend_mean=_WIDE_MEAN)
        palette = get_palette(ReportTheme.LIGHT)

        # WHEN a view is built
        drawing = build(_case("median-smaller"), labels, palette)

        # THEN the label has a patch behind it, drawn after the line
        mean = _measure_labels(drawing, labels)[0]
        left, _, right, _ = _extent(mean)
        shapes = drawing.contents
        crossing = [
            s
            for s in _shapes(drawing, Line)
            if s.x1 == s.x2 and left < s.x1 < right and s.y2 > mean.y
        ]
        assert crossing
        patch = next(
            s
            for s in _shapes(drawing, Rect)
            if s.fillColor == palette.background and _extent(s)[1] < mean.y < _extent(s)[3]
        )
        assert patch.x <= left and patch.x + patch.width >= right
        assert max(map(shapes.index, crossing)) < shapes.index(patch) < shapes.index(mean)

    @pytest.mark.parametrize("build", _BUILDERS[:2])
    def test_a_covered_line_shows_again_above_its_patch(self, build):
        """Enough of the line shows under the label above for the eye to follow it."""
        # GIVEN every case, with the usual names and with one that stacks a patched label
        palette = get_palette(ReportTheme.LIGHT)
        english = get_labels(ReportLang.EN)
        covered = 0

        for case, labels in product(_CASES, (english, replace(english, legend_mean=_WIDE_MEAN))):
            # WHEN a view is built
            drawing = build(_case(case), labels, palette)

            # THEN a line that goes on above a patch is seen there
            patches = [s for s in _shapes(drawing, Rect) if s.fillColor == palette.background]
            for patch, line in product(patches, _shapes(drawing, Line)):
                left, _, right, top = _extent(patch)
                if not (line.x1 == line.x2 and left < line.x1 < right and line.y1 < top < line.y2):
                    continue
                covered += 1
                above = [_extent(s) for s in _shapes(drawing, String)]
                bottoms = [b for x0, b, x1, _ in above if x0 <= line.x1 <= x1 and b >= top]
                assert min([line.y2, *bottoms]) - top >= 4, case
        assert covered


class TestNothingIsDrawnOutsideItsCanvas:
    """A shape drawn past the drawing's own edges overprints what surrounds it."""

    @pytest.mark.parametrize("case", list(_CASES))
    @pytest.mark.parametrize("lang", list(ReportLang))
    @pytest.mark.parametrize("build", _BUILDERS)
    def test_every_shape_stays_within_the_drawing_and_no_text_overlaps(
        self, build, lang: ReportLang, case: str
    ):
        """Nothing leaves the canvas, and no text covers another.

        A legend placed from a module constant once landed outside its own canvas and
        printed over the table beneath. Nothing failed; the page had to be looked at.
        """
        # GIVEN one of the three views
        drawing = build(_case(case), get_labels(lang), get_palette(ReportTheme.LIGHT))

        # WHEN the extent of every shape is measured
        boxes = [(s.text, _extent(s)) for s in _shapes(drawing, String)]

        # THEN all of it fits inside the canvas
        _assert_inside(drawing)
        # AND no two texts share any ground
        for (first, a), (second, b) in combinations(boxes, 2):
            apart = a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
            assert apart, f"{first!r} overlaps {second!r}"

    @pytest.mark.parametrize(
        "case",
        [
            "at-start",
            "low-spread",
            "high-spread",
            "at-end",
            "millions-at-start",
            "millions-at-end",
            "signed-at-start",
            "signed-at-end",
        ],
    )
    @pytest.mark.parametrize("build", _BUILDERS)
    def test_no_measure_line_strikes_through_an_axis_number(self, build, case: str):
        """A value at either end of the scale must leave the scale's numbers readable."""
        # GIVEN measures standing at or near an end of the scale
        palette = get_palette(ReportTheme.LIGHT)

        # WHEN a view is drawn
        drawing = build(_case(case), get_labels(ReportLang.EN), palette)

        # THEN no line of a measure passes through a number
        lines = [s for s in _shapes(drawing, Line) if s.strokeColor in _measure_colors(palette)]
        for number in (s for s in _shapes(drawing, String) if s.fontName == FONT_MONO):
            left, bottom, right, top = _extent(number)
            for line in lines:
                half = line.strokeWidth / 2
                beside = line.x1 + half <= left or line.x1 - half >= right
                crosses = not beside and line.y1 < top and line.y2 > bottom
                assert not crosses, f"a line crosses {number.text!r}"


class TestNothingIsDrawnPastTheSides:
    """Horizontal extents matter as much as vertical ones, and were not checked."""

    @pytest.mark.parametrize("lang", list(ReportLang))
    @pytest.mark.parametrize("centroid", [0.0, 3.0, 50.0, 97.0, 100.0])
    @pytest.mark.parametrize("build", _BUILDERS)
    def test_the_compromise_caption_stays_inside_the_drawing(
        self, build, lang: ReportLang, centroid: float
    ):
        """A compromise at either end of the scale must not push its label off.

        A reportlab Drawing does not clip, so a label centred on a value near the
        scale's start was drawn past the left edge and into the page's own margin --
        closer to the paper edge than anything else in the report. The vertical
        bounds test could not see it.
        """
        # GIVEN a compromise sitting at some point of the scale
        data = replace(_data(), best_compromise=FuzzyTriple(centroid, centroid, centroid))

        # WHEN a view is drawn
        drawing = build(data, get_labels(lang), get_palette(ReportTheme.LIGHT))

        # THEN every shape lies within the canvas, whichever way it is anchored
        _assert_inside(drawing)


class TestCentroidZoomsToTheData:
    """The centroid view scales to the opinions, as the page does."""

    def test_a_tight_panel_is_spread_across_the_axis(self):
        """Centroids one unit apart must not collapse into one blob.

        On a full 0-100 scale they would sit within four points of each other,
        which defeats the one thing this view exists to show. The page zooms; so
        does the report.
        """
        # GIVEN a panel whose opinions differ by a single unit, with the aggregates
        # sitting among them as they always do -- they are derived from the same
        # opinions, so an axis that ignored them would leave their markers outside.
        opinions = tuple(
            OpinionRow(f"E{i}", "Analyst", 40.0 + i, 41.0 + i, 42.0 + i) for i in range(3)
        )
        data = replace(
            _data(),
            opinions=opinions,
            arithmetic_mean=FuzzyTriple(40.0, 41.0, 42.0),
            median=FuzzyTriple(41.0, 42.0, 43.0),
            best_compromise=FuzzyTriple(40.5, 41.5, 42.5),
        )

        # WHEN the centroid view is drawn
        drawing = build_centroid_chart(
            data, get_labels(ReportLang.EN), get_palette(ReportTheme.LIGHT)
        )

        # THEN the dots are spread out, not stacked
        dots = sorted(shape.cx for shape in _dots(drawing))
        assert dots[-1] - dots[0] > drawing.width / 4

    def test_an_identical_panel_still_draws_an_axis(self):
        """When every centroid coincides the padding falls back to a fixed span."""
        # GIVEN a panel that agrees exactly
        opinions = tuple(OpinionRow(f"E{i}", "A", 40.0, 41.0, 42.0) for i in range(3))
        data = replace(
            _data(),
            opinions=opinions,
            arithmetic_mean=FuzzyTriple(40.0, 41.0, 42.0),
            median=FuzzyTriple(40.0, 41.0, 42.0),
            best_compromise=FuzzyTriple(40.0, 41.0, 42.0),
        )

        # WHEN the centroid view is drawn
        drawing = build_centroid_chart(
            data, get_labels(ReportLang.EN), get_palette(ReportTheme.LIGHT)
        )

        # THEN nothing divides by zero and the dots land in the middle
        dots = [shape.cx for shape in _dots(drawing)]
        assert dots
        assert all(0 < x < drawing.width for x in dots)
