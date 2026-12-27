"""Tests for how the report arranges what it shows.

The page does not present its three figures as equals: the compromise is the
answer, and the mean and median are how it was reached. A report that lists all
three as identical table rows tells the reader nothing about which is which.
"""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from reportlab.pdfbase.pdfmetrics import stringWidth

from api.services.export.data import (
    FuzzyTriple,
    OpinionRow,
    ReportLang,
    ResultExportData,
)
from api.services.export.fonts import FONT_SANS_BOLD
from api.services.export.labels import get_labels
from api.services.export.renderers import (
    _CARD_PADDING,
    _CONTENT_WIDTH,
    PdfResultRenderer,
)
from api.services.export.theme import ReportTheme, get_palette
from src.interpreters.agreement_level import AgreementLevel

_LOCALES = Path(__file__).parents[4] / "frontend" / "src" / "i18n" / "locales"


def _data(agreement: AgreementLevel = AgreementLevel.HIGH) -> ResultExportData:
    """Build a result carrying a given agreement reading."""
    return ResultExportData(
        project_name="Flood prevention",
        project_description=None,
        scale_min=0.0,
        scale_max=100.0,
        scale_unit="%",
        generated_at=datetime(2026, 9, 9, tzinfo=UTC),
        num_experts=13,
        max_error=3.97,
        best_compromise=FuzzyTriple(11.54, 14.19, 17.19),
        arithmetic_mean=FuzzyTriple(10.0, 13.0, 16.0),
        median=FuzzyTriple(12.0, 15.0, 18.0),
        agreement=agreement,
        likert_value=None,
        opinions=(OpinionRow("Jan Novak", "Head", 10.0, 14.0, 18.0),),
    )


def _find_badge(story) -> object | None:
    """Return the badge table from a rendered story, or None when it is absent.

    The badge is the one-cell table nested in the compromise card. Looking for it
    by structure is the point: an earlier version of these tests only asked whether
    the level's colour appeared anywhere in the finished PDF, and the Δmax bar
    paints that same colour -- so deleting the badge entirely left them green.
    """
    for flowable in story:
        rows = getattr(flowable, "_cellvalues", None)
        if not rows:
            continue
        for row in rows:
            for cell in row:
                nested = getattr(cell, "_cellvalues", None)
                if nested and len(nested) == 1 and len(nested[0]) == 1:
                    return cell
                found = _find_badge([cell]) if nested else None
                if found is not None:
                    return found
    return None


def _badge_fill(badge) -> object:
    """Return the background colour a badge table is styled with."""
    for command in badge._bkgrndcmds:
        if command[0] == "BACKGROUND":
            return command[3]
    raise AssertionError("the badge carries no BACKGROUND command")


class TestAgreementBadge:
    """The verdict is shown in colour and in words, as the card on the page is."""

    @pytest.mark.parametrize(
        ("agreement", "field"),
        [
            (AgreementLevel.HIGH, "agreement_high"),
            (AgreementLevel.MODERATE, "agreement_moderate"),
            (AgreementLevel.LOW, "agreement_low"),
        ],
    )
    @pytest.mark.parametrize("theme", list(ReportTheme))
    def test_the_badge_is_filled_with_the_colour_of_its_level(
        self, theme: ReportTheme, agreement: AgreementLevel, field: str
    ):
        """Each level fills the badge with that level's token and inks its text with the pair."""
        # GIVEN a result read at one agreement level
        palette = get_palette(theme)
        renderer = PdfResultRenderer(palette)

        # WHEN the story is assembled
        badge = _find_badge(renderer._story(_data(agreement), get_labels(ReportLang.EN)))

        # THEN the badge exists and carries that fill and that text colour
        assert badge is not None, "the compromise card has no badge"
        assert _badge_fill(badge) is getattr(palette, field)
        assert badge._cellvalues[0][0].style.textColor is getattr(palette, f"{field}_text")

    @pytest.mark.parametrize("level", list(AgreementLevel))
    @pytest.mark.parametrize("lang", list(ReportLang))
    def test_the_badge_uses_the_wording_of_the_card_on_the_page(
        self, lang: ReportLang, level: AgreementLevel
    ):
        """The report's badge reads "High Confidence", as the card badge on the page does."""
        # GIVEN the page's own text for one language and level
        texts = json.loads((_LOCALES / lang.value / "projects.json").read_text(encoding="utf-8"))
        renderer = PdfResultRenderer(get_palette(ReportTheme.LIGHT))

        # WHEN the badge is found
        badge = _find_badge(renderer._story(_data(level), get_labels(lang)))

        # THEN it says exactly that
        assert badge is not None
        assert badge._cellvalues[0][0].text == texts["detail"]["confidenceLevel"][level.value]


def _header_rows(flowables) -> list[list[object]]:
    """Return the first row of every table in the flowables, nested ones included."""
    found = []
    for flowable in flowables:
        rows = getattr(flowable, "_cellvalues", None)
        if not rows:
            continue
        found.append(list(rows[0]))
        for row in rows:
            found.extend(_header_rows(row))
    return found


class TestTheNamesOfTheThreeValues:
    """An expert's estimate and a calculated number have names of their own."""

    @pytest.mark.parametrize(
        ("lang", "calculated", "estimate"),
        [
            (ReportLang.EN, ["Lower", "Peak", "Upper"], ["Lowest", "Best guess", "Highest"]),
            (
                ReportLang.CS,
                ["Doln\u00ed", "Vrchol", "Horn\u00ed"],
                ["Nejni\u017e\u0161\u00ed", "Nejlep\u0161\u00ed odhad", "Nejvy\u0161\u0161\u00ed"],
            ),
        ],
    )
    def test_each_table_heads_its_columns_with_the_names_of_its_values(
        self, lang: ReportLang, calculated: list[str], estimate: list[str]
    ):
        """The compromise card and the results table name calculated values, the opinions
        table names the experts' estimates."""
        # GIVEN a report in one language
        labels = get_labels(lang)
        renderer = PdfResultRenderer(get_palette(ReportTheme.LIGHT))

        # WHEN its tables are read
        headers = _header_rows(renderer._story(_data(), labels))
        card = next(
            [cell.text for cell in row]
            for row in headers
            if len(row) == 3 and hasattr(row[0], "text")
        )
        results = next(row for row in headers if row[0] == "")
        opinions = next(row for row in headers if row[0] == labels.col_expert)

        # THEN each carries the names of what it lists
        assert card == calculated
        assert results[1:4] == calculated
        assert opinions[2:5] == estimate

    @pytest.mark.parametrize("lang", list(ReportLang))
    def test_each_head_of_the_opinions_table_fits_its_column(self, lang: ReportLang):
        """A head is a plain string, which reportlab draws past its cell instead of wrapping."""
        # GIVEN the opinions table of a report in one language
        renderer = PdfResultRenderer(get_palette(ReportTheme.LIGHT))
        table = renderer._opinions_table(_data(), get_labels(lang))

        # WHEN each head is measured as it is drawn, in the bold face with the cell's padding
        widths = [
            stringWidth(head, style.fontname, style.fontsize)
            + style.leftPadding
            + style.rightPadding
            for head, style in zip(table._cellvalues[0], table._cellStyles[0], strict=True)
        ]

        # THEN none is wider than its column, and the head's face is the bold one
        assert {style.fontname for style in table._cellStyles[0]} == {FONT_SANS_BOLD}
        for width, column in zip(widths, table._colWidths, strict=True):
            assert width <= column


class TestNothingOverflowsThePage:
    """Every table fits what its parent actually leaves it, not just the page."""

    def test_no_table_is_wider_than_the_space_it_sits_in(self):
        """Measured against the parent's inner width, at every nesting depth.

        An earlier version of this test compared every table to the printable page
        width, and so did not notice the triple inside the compromise card: it was
        two points too wide for the card's padding while still narrower than the
        page. Verified by putting the hardcoded widths back -- that version passed,
        this one fails.
        """
        # GIVEN a rendered story
        renderer = PdfResultRenderer(get_palette(ReportTheme.LIGHT))
        story = renderer._story(_data(), get_labels(ReportLang.EN))

        def check(flowables, available: float, where: str) -> None:
            """Assert each table fits ``available``, then recurse into its cells."""
            for flowable in flowables:
                cols = getattr(flowable, "_colWidths", None)
                rows = getattr(flowable, "_cellvalues", None)
                if not cols or not all(isinstance(c, int | float) for c in cols):
                    continue
                total = sum(cols)
                assert total <= available + 0.01, (
                    f"{where}: table of {total:.2f}pt in {available:.2f}pt of space"
                )
                if not rows:
                    continue
                # A nested table gets its column's width, less this table's padding.
                padding = 2 * _CARD_PADDING if total == pytest.approx(_CONTENT_WIDTH) else 0
                for row in rows:
                    for column, cell in enumerate(row):
                        inner = cols[column] - padding
                        check([cell], inner, f"{where} > column {column}")

        # WHEN each table is measured against the space its parent leaves
        # THEN none of them overflows it
        check(story, _CONTENT_WIDTH, "story")


class TestConfidenceBar:
    """The Δmax bar shows the share of the scale, filled and stated."""

    @pytest.mark.parametrize(
        ("max_error", "expected_share"),
        [(0.0, 0.0), (20.0, 0.2), (50.0, 0.5), (100.0, 1.0), (140.0, 1.0)],
    )
    def test_the_filled_width_is_the_share_of_the_scale(
        self, max_error: float, expected_share: float
    ):
        """The fill is Δmax over the scale's width, clamped at full.

        An error wider than the scale is possible arithmetic, and the page clamps
        it the same way rather than drawing past the end of the bar.
        """
        # GIVEN a result whose error is some share of a 0-100 scale
        data = replace(_data(), max_error=max_error)
        renderer = PdfResultRenderer(get_palette(ReportTheme.LIGHT))

        # WHEN the bar is built
        row = renderer._confidence_bar(data, get_labels(ReportLang.EN))
        drawing = row._cellvalues[0][1]
        track, *fill = drawing.contents

        # THEN the track is an outline, and the filled rectangle covers exactly that share of it
        assert track.fillColor is None and track.strokeColor is not None
        drawn = fill[0].width if fill else 0.0
        assert drawn == pytest.approx(track.width * expected_share)

    def test_a_zero_error_draws_no_fill_at_all(self):
        """Nothing is drawn rather than a zero-width rectangle."""
        # GIVEN a result with no error
        data = replace(_data(), max_error=0.0)

        # WHEN the bar is built
        row = PdfResultRenderer(get_palette(ReportTheme.LIGHT))._confidence_bar(
            data, get_labels(ReportLang.EN)
        )

        # THEN only the track is present
        assert len(row._cellvalues[0][1].contents) == 1

    @pytest.mark.parametrize(
        ("max_error", "agreement", "caption"),
        [
            (5.0, AgreementLevel.HIGH, "(5% of the scale)"),
            (5.4, AgreementLevel.MODERATE, "(5.4% of the scale)"),
            (5.9744, AgreementLevel.MODERATE, "(5.97% of the scale)"),
            (10.4, AgreementLevel.LOW, "(10.4% of the scale)"),
            (20.0, AgreementLevel.LOW, "(20% of the scale)"),
        ],
    )
    def test_the_caption_states_the_share_as_a_percentage(
        self, max_error: float, agreement: AgreementLevel, caption: str
    ):
        """The share keeps at most two decimals and drops trailing zeros."""
        # GIVEN an error with the level it reads as on a 0-100 scale
        data = replace(_data(agreement), max_error=max_error)

        # WHEN the bar is built
        row = PdfResultRenderer(get_palette(ReportTheme.LIGHT))._confidence_bar(
            data, get_labels(ReportLang.EN)
        )

        # THEN the caption names that share
        assert caption in row._cellvalues[0][0].text
