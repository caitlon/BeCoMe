"""Draw the three chart views of a result as reportlab Drawings.

Landscape and Centroid put every expert on one axis with the aggregates as lines across
it. Triangle overlays the three aggregated fuzzy numbers, each with vertices
``(lower, 0)``, ``(peak, 1)`` and ``(upper, 0)``, so the PDF mirrors the "Triangle"
chart from the web UI. The measures read without colour: the mean is dashed, the median
dotted, the best compromise solid and heavier, and each line carries its name and value.
Colours come from the report palette and follow the theme: blue mean, green median, and a
compromise in the foreground ink.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String
from reportlab.lib import colors
from reportlab.pdfbase.pdfmetrics import stringWidth

from api.services.export.data import ResultExportData
from api.services.export.fonts import FONT_MONO, FONT_SANS, register_fonts
from api.services.export.labels import ResultLabels
from api.services.export.measure_labels import Measure, centred, place_labels
from api.services.export.theme import ExportPalette

_WIDTH = 440.0
_PLOT_X0 = 42.0
_PLOT_X1 = _WIDTH - 16.0
_PLOT_Y0 = 38.0
_PLOT_Y1 = 200.0

_TICK_SIZE = 8
_LABEL_SIZE = 9

# Dash and width tell the three measures apart without colour.
_MEAN_DASH: list[float] = [6, 3]
_MEDIAN_DASH: list[float] = [1.5, 3]
_BEST_WIDTH = 2.5

_ROW_HEIGHT = 16.0
# Height of a label's baseline above the bottom of its row, and of its text above that.
_BASELINE = 3.0
_TEXT_RISE = 7.0


@dataclass(frozen=True, slots=True)
class _Mark:
    """How one measure is drawn: its label and the style of its line."""

    text: str
    ink: colors.Color
    color: colors.Color
    dash: list[float] | None
    width: float


def _marks(
    data: ResultExportData,
    labels: ResultLabels,
    palette: ExportPalette,
    width: float,
    best_note: str = "",
) -> tuple[_Mark, _Mark, _Mark]:
    """Describe the mean, the median and the best compromise, in that order.

    :param data: Assembled result data.
    :param labels: Localized names of the measures.
    :param palette: Colours for this report's theme.
    :param width: Line width of the mean and the median.
    :param best_note: Text to follow the compromise's value.
    :return: One mark per measure.
    """
    mean = f"{labels.legend_mean} {data.arithmetic_mean.centroid:.2f}"
    median = f"{labels.legend_median} {data.median.centroid:.2f}"
    best = f"{labels.best_short} {data.best_compromise.centroid:.2f}{best_note}"
    ink = palette.foreground
    return (
        _Mark(mean, palette.subtitle, palette.chart_mean, _MEAN_DASH, width),
        _Mark(median, palette.subtitle, palette.chart_median, _MEDIAN_DASH, width),
        _Mark(best, ink, ink, None, _BEST_WIDTH),
    )


def _add_measures(
    drawing: Drawing,
    marks: Sequence[_Mark],
    xs: Sequence[float],
    feet: Sequence[float],
    floor: float,
    palette: ExportPalette,
    line_width: float | None = None,
) -> None:
    """Draw each measure's line up to its own label, then the labels on top.

    This also sets the drawing's height, which depends on how many label rows are used.

    :param drawing: Drawing to add to.
    :param marks: Mean, median and best compromise.
    :param xs: Where each line stands, in the same order.
    :param feet: Height each line starts from.
    :param floor: Bottom of the lowest label row.
    :param palette: Colours for this report's theme.
    :param line_width: Width that replaces the marks' own, for thin leader lines.
    """
    widths = [stringWidth(mark.text, FONT_SANS, _LABEL_SIZE) for mark in marks]
    mean, median, best = map(Measure, xs, widths)
    layout = place_labels(mean, median, best, drawing.width)
    drawing.height = floor + layout.rows * _ROW_HEIGHT
    places = (layout.mean, layout.median, layout.best)
    baselines = [floor + (layout.rows - 1 - p.row) * _ROW_HEIGHT + _BASELINE for p in places]
    # A line ends beside its label, or under one that is centred, or that is the compromise's in
    # the top row, which an edge of the canvas anchors to itself.
    under = [place.anchor == "middle" for place in places]
    under[2] = under[2] or layout.best.row == 0
    tops = [
        baseline - _BASELINE if below else baseline + _TEXT_RISE
        for baseline, below in zip(baselines, under, strict=True)
    ]
    for mark, x, foot, top in zip(marks, xs, feet, tops, strict=True):
        stroke = line_width or mark.width
        drawing.add(
            Line(
                x,
                foot,
                x,
                top,
                strokeColor=mark.color,
                strokeWidth=stroke,
                strokeDashArray=mark.dash,
            )
        )

    texts = []
    for mark, place, width, baseline in zip(marks, places, widths, baselines, strict=True):
        left = place.left_edge(width)
        bottom = baseline - 2.5
        # A Drawing has no text halo, so a patch of the page hides a line under a label.
        if any(
            left - 1 < x < left + width + 1 and top > bottom
            for x, top in zip(xs, tops, strict=True)
        ):
            start, end = max(left - 1, 0.0), min(left + width + 1, drawing.width)
            drawing.add(
                Rect(
                    start,
                    bottom,
                    end - start,
                    11,
                    fillColor=palette.background,
                    strokeColor=None,
                )
            )
        texts.append(
            String(
                place.x,
                baseline,
                mark.text,
                fontName=FONT_SANS,
                fontSize=_LABEL_SIZE,
                fillColor=mark.ink,
                textAnchor=place.anchor,
            )
        )
    for text in texts:
        drawing.add(text)


def build_triangle_chart(
    data: ResultExportData, labels: ResultLabels, palette: ExportPalette
) -> Drawing:
    """Build the overlaid fuzzy-triangle chart for a result export.

    :param data: Assembled result data (provides the scale and the three
        aggregated fuzzy numbers).
    :param labels: Localized names of the three measures.
    :param palette: Colours for this report's theme.
    :return: A reportlab Drawing flowable ready to add to a PDF story.
    """
    register_fonts()
    drawing = Drawing(_WIDTH, _PLOT_Y1)
    span = data.scale_max - data.scale_min

    def to_x(value: float) -> float:
        return _PLOT_X0 + (value - data.scale_min) / span * (_PLOT_X1 - _PLOT_X0)

    def to_y(membership: float) -> float:
        return _PLOT_Y0 + membership * (_PLOT_Y1 - _PLOT_Y0)

    _add_axes(drawing, data, to_x, to_y, palette)
    triples = (data.arithmetic_mean, data.median, data.best_compromise)
    marks = _marks(data, labels, palette, width=2)
    for triple, mark in zip(triples, marks, strict=True):
        drawing.add(
            PolyLine(
                points=[
                    to_x(triple.lower),
                    to_y(0.0),
                    to_x(triple.peak),
                    to_y(1.0),
                    to_x(triple.upper),
                    to_y(0.0),
                ],
                strokeColor=mark.color,
                strokeWidth=mark.width,
                strokeDashArray=mark.dash,
            )
        )
    _add_measures(
        drawing,
        marks,
        xs=[to_x(triple.peak) for triple in triples],
        feet=[to_y(1.0)] * 3,
        floor=_PLOT_Y1 + 4,
        palette=palette,
        line_width=1,
    )
    return drawing


def _add_axes(
    drawing: Drawing,
    data: ResultExportData,
    to_x: Callable[[float], float],
    to_y: Callable[[float], float],
    palette: ExportPalette,
) -> None:
    """Draw the plot box, membership ticks and value ticks."""
    for end_x, end_y in ((_PLOT_X1, _PLOT_Y0), (_PLOT_X0, _PLOT_Y1)):
        drawing.add(
            Line(
                _PLOT_X0,
                _PLOT_Y0,
                end_x,
                end_y,
                strokeColor=palette.subtitle,
                strokeWidth=0.5,
            )
        )
    for membership in (0.0, 1.0):
        drawing.add(
            String(
                _PLOT_X0 - 6,
                to_y(membership) - 3,
                f"{membership:.0f}",
                fontName=FONT_MONO,
                fontSize=_TICK_SIZE,
                fillColor=palette.subtitle,
                textAnchor="end",
            )
        )
    mid = (data.scale_min + data.scale_max) / 2
    ticks = ((data.scale_min, "start"), (mid, "middle"), (data.scale_max, "end"))
    for value, anchor in ticks:
        drawing.add(
            String(
                to_x(value),
                _PLOT_Y0 - 12,
                f"{value:.1f}",
                fontName=FONT_MONO,
                fontSize=_TICK_SIZE,
                fillColor=palette.subtitle,
                textAnchor=anchor,
            )
        )


# Landscape and Centroid keep the page's own proportions: it draws them in a
# 400x100 viewBox with the axis inset 40 on the left and 320 wide, so the same
# tenth-of-width inset is used here rather than a second set of numbers.
_STRIP_WIDTH = 440.0
_STRIP_INSET = _STRIP_WIDTH * 0.1
_STRIP_SPAN = _STRIP_WIDTH * 0.8
_STRIP_AXIS_Y = 44.0
# The compromise line reaches lowest under the axis, and the end numbers stand below it.
_BEST_DEPTH = 18.0
_END_BASELINE = _STRIP_AXIS_Y - _BEST_DEPTH - _TICK_SIZE - 2
# The lowest label row starts clear of the dots.
_STRIP_LABEL_FLOOR = _STRIP_AXIS_Y + 10
_KEY_BASELINE = 4.0
_KEY_RADIUS = 2.5
_DOT_OPACITY = 0.7


def _strip_axis(
    drawing: Drawing,
    data: ResultExportData,
    palette: ExportPalette,
    axis_y: float,
    bounds: tuple[float, float] | None = None,
) -> Callable[[float], float]:
    """Draw a horizontal scale axis with its end labels, and return its mapping.

    :param drawing: Drawing to add the axis to.
    :param data: Assembled result data, for the scale bounds.
    :param palette: Colours for this report's theme.
    :param axis_y: Height at which to draw the axis.
    :param bounds: Range the axis covers, defaulting to the project's full scale.
    :return: Function mapping a value on that range to an x coordinate.
    """
    low, high = bounds if bounds else (data.scale_min, data.scale_max)
    span = high - low

    def to_x(value: float) -> float:
        share = (value - low) / span if span else 0.0
        return _STRIP_INSET + share * _STRIP_SPAN

    drawing.add(
        Line(
            _STRIP_INSET,
            axis_y,
            _STRIP_INSET + _STRIP_SPAN,
            axis_y,
            strokeColor=palette.subtitle,
            strokeWidth=0.5,
        )
    )
    for value, end in ((low, _STRIP_INSET), (high, _STRIP_INSET + _STRIP_SPAN)):
        text = f"{value:.1f}"
        room = stringWidth(text, FONT_MONO, _TICK_SIZE)
        place = centred(Measure(end, room), drawing.width)
        drawing.add(
            String(
                place.x,
                _END_BASELINE,
                text,
                fontName=FONT_MONO,
                fontSize=_TICK_SIZE,
                fillColor=palette.subtitle,
                textAnchor=place.anchor,
            )
        )
    return to_x


def _add_dot_key(drawing: Drawing, text: str, fill: colors.Color, palette: ExportPalette) -> None:
    """Say under the axis what one dot stands for.

    :param drawing: Drawing to add the key to.
    :param text: What a dot is.
    :param fill: Colour of the dots on the axis.
    :param palette: Colours for this report's theme.
    """
    dot = Circle(_STRIP_INSET + _KEY_RADIUS, _KEY_BASELINE + _KEY_RADIUS, _KEY_RADIUS)
    dot.fillColor, dot.fillOpacity, dot.strokeColor = fill, _DOT_OPACITY, None
    drawing.add(dot)
    drawing.add(
        String(
            _STRIP_INSET + 2 * _KEY_RADIUS + 4,
            _KEY_BASELINE,
            text,
            fontName=FONT_SANS,
            fontSize=_TICK_SIZE,
            fillColor=palette.subtitle,
        )
    )


def build_landscape_chart(
    data: ResultExportData, labels: ResultLabels, palette: ExportPalette
) -> Drawing:
    """Build the landscape view: every opinion on one axis, aggregates marked.

    This is the view the page opens on, which is why the report leads with it. It
    answers a question the triangles cannot at a glance: whether the panel is one
    cluster or two, and where the compromise sits relative to them.

    :param data: Assembled result data.
    :param labels: Localized names of the measures and of a dot.
    :param palette: Colours for this report's theme.
    :return: A reportlab Drawing flowable ready to add to a PDF story.
    """
    register_fonts()
    drawing = Drawing(_STRIP_WIDTH, _STRIP_LABEL_FLOOR)
    axis_y = _STRIP_AXIS_Y
    to_x = _strip_axis(drawing, data, palette, axis_y)

    for opinion in data.opinions:
        drawing.add(
            Circle(
                to_x(opinion.centroid),
                axis_y,
                4,
                fillColor=palette.subtitle,
                fillOpacity=_DOT_OPACITY,
                strokeColor=None,
            )
        )

    triples = (data.arithmetic_mean, data.median, data.best_compromise)
    xs = [to_x(triple.centroid) for triple in triples]
    _add_measures(
        drawing,
        _marks(data, labels, palette, width=1.5, best_note=f" \u00b1 {data.max_error:.2f}"),
        xs,
        feet=[axis_y - 10, axis_y - 10, axis_y - _BEST_DEPTH],
        floor=_STRIP_LABEL_FLOOR,
        palette=palette,
    )
    drawing.add(Circle(xs[2], axis_y, 5, fillColor=palette.primary, strokeColor=None))
    _add_dot_key(drawing, labels.col_expert, palette.subtitle, palette)
    return drawing


def _centroid_bounds(data: ResultExportData) -> tuple[float, float]:
    """Return the range the centroid view covers: the data, plus breathing room.

    The page zooms this view to the opinions rather than showing the whole scale,
    and that is the point of it: collapsed to single points on a full scale, a
    tight panel becomes one indistinguishable blob, which is the opposite of what
    the view is for. Padding is 15% of the spread, or 5 units when every centroid
    coincides -- the same rule the page uses.

    :param data: Assembled result data.
    :return: Lower and upper bound of the axis.
    """
    values = [opinion.centroid for opinion in data.opinions] or [
        data.scale_min,
        data.scale_max,
    ]
    values += [
        data.arithmetic_mean.centroid,
        data.median.centroid,
        data.best_compromise.centroid,
    ]
    low, high = min(values), max(values)
    padding = (high - low) * 0.15 or 5.0
    return low - padding, high + padding


def build_centroid_chart(
    data: ResultExportData, labels: ResultLabels, palette: ExportPalette
) -> Drawing:
    """Build the centroid view: one dot per opinion, the aggregates as lines.

    Collapsing each opinion to its centre of gravity turns a crowd of overlapping
    triangles into something countable, which is what settles the question of
    whether a small Δmax means the panel agreed.

    :param data: Assembled result data.
    :param labels: Localized names of the measures and of a dot.
    :param palette: Colours for this report's theme.
    :return: A reportlab Drawing flowable ready to add to a PDF story.
    """
    register_fonts()
    drawing = Drawing(_STRIP_WIDTH, _STRIP_LABEL_FLOOR)
    axis_y = _STRIP_AXIS_Y
    to_x = _strip_axis(drawing, data, palette, axis_y, bounds=_centroid_bounds(data))

    for opinion in data.opinions:
        drawing.add(
            Circle(
                to_x(opinion.centroid),
                axis_y,
                3.5,
                fillColor=palette.primary,
                fillOpacity=_DOT_OPACITY,
                strokeColor=None,
            )
        )

    triples = (data.arithmetic_mean, data.median, data.best_compromise)
    _add_measures(
        drawing,
        _marks(data, labels, palette, width=1.5),
        [to_x(triple.centroid) for triple in triples],
        feet=[axis_y - 16] * 3,
        floor=_STRIP_LABEL_FLOOR,
        palette=palette,
    )
    _add_dot_key(drawing, labels.col_centroid, palette.primary, palette)
    return drawing
