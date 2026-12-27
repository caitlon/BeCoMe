"""Unit tests for the result-export renderers and service."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from pypdf import PdfReader

from api.db.models import CalculationResult, ExpertOpinion, Project, User
from api.services.export.data import (
    ExportFormat,
    FuzzyTriple,
    OpinionRow,
    ReportLang,
    ResultExportData,
)
from api.services.export.labels import get_labels
from api.services.export.renderers import (
    CsvResultRenderer,
    PdfResultRenderer,
    get_renderer,
)
from api.services.export.result_export_service import ResultExportService
from api.services.export.theme import ReportTheme, get_palette
from src.interpreters.agreement_level import AgreementLevel
from src.interpreters.likert_interpreter import _LEVELS
from tests.shared.pdf_inspection import as_fractions, fill_colours

_LOCALES = Path(__file__).parents[4] / "frontend" / "src" / "i18n" / "locales"


def _pdf_text(content: bytes) -> str:
    """Read the text of every page of a PDF, as one line."""
    pages = PdfReader(BytesIO(content)).pages
    return " ".join(" ".join(page.extract_text() for page in pages).split())


@pytest.fixture
def export_data() -> ResultExportData:
    """A fully populated result data structure for renderer tests."""
    return ResultExportData(
        project_name="Floods 2021",
        project_description="Flood prevention",
        scale_min=0.0,
        scale_max=100.0,
        scale_unit="points",
        generated_at=datetime(2026, 6, 28, 12, 0, tzinfo=UTC),
        num_experts=2,
        max_error=3.5,
        agreement=AgreementLevel.HIGH,
        best_compromise=FuzzyTriple(10.0, 20.0, 30.0),
        arithmetic_mean=FuzzyTriple(9.0, 19.0, 29.0),
        median=FuzzyTriple(11.0, 21.0, 31.0),
        likert_value=25,
        opinions=(
            OpinionRow("Alice Smith", "Analyst", 10.0, 20.0, 30.0),
            OpinionRow("Bob Jones", "Lead", 12.0, 22.0, 32.0),
        ),
    )


class TestCsvResultRenderer:
    """Tests for the CSV renderer."""

    def test_render_contains_opinions_and_summary(self, export_data: ResultExportData):
        """The CSV carries the opinions table and the aggregated summary."""
        content = CsvResultRenderer().render(export_data, get_labels(ReportLang.EN))
        text = content.decode("utf-8-sig")
        assert "Expert" in text
        assert "Centroid" in text
        assert "Alice Smith" in text
        assert "Analyst" in text
        assert "Aggregated results" in text
        assert "Rather disagree" in text

    @pytest.mark.parametrize(
        ("lang", "heads"),
        [
            (ReportLang.EN, "Lower,Peak,Upper"),
            (ReportLang.CS, "Doln\u00ed,Vrchol,Horn\u00ed"),
        ],
    )
    def test_both_tables_keep_the_names_of_the_calculated_values(
        self, export_data: ResultExportData, lang: ReportLang, heads: str
    ):
        """The headers are what people's spreadsheets already read, so the experts' table
        keeps them too."""
        text = CsvResultRenderer().render(export_data, get_labels(lang)).decode("utf-8-sig")
        assert text.count(heads) == 2

    @pytest.mark.parametrize(
        ("lang", "row"),
        [
            (ReportLang.EN, "Max Error (\u0394max),3.5000"),
            (ReportLang.CS, "Max. chyba (\u0394max),3.5000"),
        ],
    )
    def test_the_maximum_error_row_keeps_its_text(
        self, export_data: ResultExportData, lang: ReportLang, row: str
    ):
        """The PDF spells the name out; people's spreadsheets keep reading the CSV's short one."""
        text = CsvResultRenderer().render(export_data, get_labels(lang)).decode("utf-8-sig")
        assert row in text.splitlines()

    def test_render_uses_czech_labels(self, export_data: ResultExportData):
        """Requesting Czech localizes both the headers and the Likert decision."""
        text = (
            CsvResultRenderer().render(export_data, get_labels(ReportLang.CS)).decode("utf-8-sig")
        )
        assert "Pozice" in text
        assert "Těžiště" in text
        assert "Spíše nesouhlasím" in text

    def test_render_starts_with_utf8_bom(self, export_data: ResultExportData):
        """The CSV opens with a UTF-8 BOM so spreadsheets detect the encoding."""
        content = CsvResultRenderer().render(export_data, get_labels(ReportLang.EN))
        assert content.startswith(b"\xef\xbb\xbf")

    def test_render_neutralizes_formula_injection(self):
        """Expert text starting with a formula trigger is quoted as inert text."""
        data = ResultExportData(
            project_name="P",
            project_description=None,
            scale_min=0.0,
            scale_max=100.0,
            scale_unit="",
            generated_at=datetime(2026, 6, 28, tzinfo=UTC),
            num_experts=1,
            max_error=1.0,
            agreement=AgreementLevel.HIGH,
            best_compromise=FuzzyTriple(1.0, 2.0, 3.0),
            arithmetic_mean=FuzzyTriple(1.0, 2.0, 3.0),
            median=FuzzyTriple(1.0, 2.0, 3.0),
            likert_value=None,
            opinions=(OpinionRow("=HYPERLINK(1)", "@evil", 1.0, 2.0, 3.0),),
        )

        text = CsvResultRenderer().render(data, get_labels(ReportLang.EN)).decode("utf-8-sig")

        assert "'=HYPERLINK(1)" in text
        assert "'@evil" in text


class TestPdfResultRenderer:
    """Tests for the PDF renderer."""

    def test_render_returns_pdf_bytes(self, export_data: ResultExportData):
        """The PDF renderer produces a non-trivial PDF document."""
        content = PdfResultRenderer(get_palette(ReportTheme.LIGHT)).render(
            export_data, get_labels(ReportLang.EN)
        )
        assert content.startswith(b"%PDF")
        assert len(content) > 1000

    def test_render_czech_without_likert_or_description(self, export_data: ResultExportData):
        """A Czech report without optional fields still renders without error."""
        data = replace(export_data, likert_value=None, project_description=None)
        content = PdfResultRenderer(get_palette(ReportTheme.LIGHT)).render(
            data, get_labels(ReportLang.CS)
        )
        assert content.startswith(b"%PDF")

    @pytest.mark.parametrize("lang", list(ReportLang))
    @pytest.mark.parametrize(
        ("offset_hours", "local"),
        [(0, (2026, 6, 28, 16, 30)), (9, (2026, 6, 29, 1, 30)), (-5, (2026, 6, 28, 11, 30))],
    )
    def test_generated_at_is_printed_as_utc_time(
        self,
        export_data: ResultExportData,
        lang: ReportLang,
        offset_hours: int,
        local: tuple[int, int, int, int, int],
    ):
        """The time labelled UTC is the UTC time, whatever zone the value arrives in."""
        # GIVEN one instant, 16:30 UTC, written in a given zone
        zone = timezone(timedelta(hours=offset_hours))
        data = replace(export_data, generated_at=datetime(*local, tzinfo=zone))
        labels = get_labels(lang)

        # WHEN
        content = PdfResultRenderer(get_palette(ReportTheme.LIGHT)).render(data, labels)

        # THEN
        text = _pdf_text(content)
        assert f"{labels.generated_at}: 2026-06-28 16:30 UTC" in text

    @pytest.mark.parametrize("lang", list(ReportLang))
    @pytest.mark.parametrize(("upper", "sentence"), [(None, "closest"), (50, "between")])
    def test_the_step_is_said_in_the_words_of_the_page(
        self, export_data: ResultExportData, lang: ReportLang, upper: int | None, sentence: str
    ):
        """An agreement project gets the page's two sentences, and no label of a decision."""
        # GIVEN the texts of the result page
        labels = get_labels(lang)
        locale = _LOCALES / lang.value / "projects.json"
        page = json.loads(locale.read_text(encoding="utf-8"))["detail"]["agreementScale"]
        said = page[sentence]
        for name, value in {
            "step": page["step"]["25"],
            "value": "25",
            "upperStep": page["step"]["50"],
            "upperValue": "50",
        }.items():
            said = said.replace(f"{{{{{name}}}}}", value)

        # WHEN
        content = PdfResultRenderer(get_palette(ReportTheme.LIGHT)).render(
            replace(export_data, likert_upper_value=upper), labels
        )

        # THEN
        text = _pdf_text(content)
        assert f"{said} {page['notAgreement']}" in text
        assert labels.likert_decision not in text

    def test_a_result_off_the_agreement_scale_names_no_step(self, export_data: ResultExportData):
        """Without a step both sentences stay out of the report."""
        labels = get_labels(ReportLang.EN)

        content = PdfResultRenderer(get_palette(ReportTheme.LIGHT)).render(
            replace(export_data, likert_value=None), labels
        )

        text = _pdf_text(content)
        assert "agreement scale" not in text
        assert "agree with each other" not in text

    def test_dark_report_paints_the_page_in_the_dark_background(
        self, export_data: ResultExportData
    ):
        """A dark report fills the page, instead of leaving the viewer's white.

        Without an explicit fill the page stays white and only the text turns
        pale, which is the worst of both themes: unreadable and still not dark.
        """
        # GIVEN the dark palette
        palette = get_palette(ReportTheme.DARK)

        # WHEN the report is rendered in it
        content = PdfResultRenderer(palette).render(export_data, get_labels(ReportLang.EN))

        # THEN the page carries that background as a fill colour
        assert as_fractions(palette.background) in fill_colours(content)

    def test_light_report_does_not_paint_the_dark_background(self, export_data: ResultExportData):
        """The light report must not carry the dark theme's page fill."""
        # GIVEN the light palette
        # WHEN the report is rendered in it
        content = PdfResultRenderer(get_palette(ReportTheme.LIGHT)).render(
            export_data, get_labels(ReportLang.EN)
        )

        # THEN nothing paints the dark background
        dark = as_fractions(get_palette(ReportTheme.DARK).background)
        assert dark not in fill_colours(content)

    def test_render_wraps_long_expert_text(self, export_data: ResultExportData):
        """Long expert names/positions are wrapped (Paragraph), not clipped."""
        long_text = "Very long expert identification text that exceeds the cell " * 3
        data = replace(export_data, opinions=(OpinionRow(long_text, long_text, 10.0, 20.0, 30.0),))
        content = PdfResultRenderer(get_palette(ReportTheme.LIGHT)).render(
            data, get_labels(ReportLang.EN)
        )
        assert content.startswith(b"%PDF")


class TestResultLabels:
    """Tests for the localized report labels."""

    @pytest.mark.parametrize("lang", list(ReportLang))
    def test_every_likert_level_has_a_decision_text(self, lang: ReportLang):
        """The renderers look a level up directly, so no language may miss one."""
        assert set(get_labels(lang).likert_decisions) == set(_LEVELS)

    @pytest.mark.parametrize("lang", list(ReportLang))
    def test_the_compromise_is_named_by_the_method_in_a_chart(self, lang: ReportLang):
        """The line of the best compromise is labelled with the method's name."""
        assert get_labels(lang).best_short == "BeCoMe"


class TestRendererFactory:
    """Tests for the renderer factory."""

    def test_returns_pdf_renderer(self):
        """PDF maps to the PDF renderer."""
        assert isinstance(get_renderer(ExportFormat.PDF, ReportTheme.LIGHT), PdfResultRenderer)

    def test_returns_csv_renderer(self):
        """CSV maps to the CSV renderer."""
        assert isinstance(get_renderer(ExportFormat.CSV, ReportTheme.LIGHT), CsvResultRenderer)


class TestResultExportServiceHelpers:
    """Tests for the service's filename and naming helpers."""

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("Floods 2021!", "floods-2021"),
            ("  Budget  Case  ", "budget-case"),
            ("Povodně", "povodne"),
            ("Protipovodňová opatření \u2013 Opava 2027", "protipovodnova-opatreni-opava-2027"),
            ("Привет", "project"),
            ("***", "project"),
            ("", "project"),
        ],
    )
    def test_slug(self, name: str, expected: str):
        """Project names become ASCII, filename-safe slugs."""
        assert ResultExportService._slug(name) == expected

    def test_full_name(self):
        """The expert display name joins first and last name."""
        user = User(
            id=uuid4(),
            email="a@example.com",
            hashed_password="h",
            first_name="Alice",
            last_name="Smith",
        )
        assert ResultExportService._full_name(user) == "Alice Smith"


def _project() -> Project:
    """A Likert-scaled project for service tests."""
    return Project(id=uuid4(), name="Budget 2026", admin_id=uuid4(), scale_min=0.0, scale_max=100.0)


def _calc_result(project_id) -> CalculationResult:
    """A cached calculation result for the given project."""
    return CalculationResult(
        id=uuid4(),
        project_id=project_id,
        best_compromise_lower=10.0,
        best_compromise_peak=20.0,
        best_compromise_upper=30.0,
        arithmetic_mean_lower=10.0,
        arithmetic_mean_peak=20.0,
        arithmetic_mean_upper=30.0,
        median_lower=10.0,
        median_peak=20.0,
        median_upper=30.0,
        max_error=2.0,
        agreement=AgreementLevel.HIGH,
        num_experts=1,
    )


def _opinion(project_id, user_id) -> ExpertOpinion:
    """An opinion submitted to the given project."""
    return ExpertOpinion(
        id=uuid4(),
        project_id=project_id,
        user_id=user_id,
        position="Analyst",
        lower_bound=10.0,
        peak=20.0,
        upper_bound=30.0,
    )


def _user() -> User:
    """An expert user."""
    return User(
        id=uuid4(),
        email="expert@example.com",
        hashed_password="h",
        first_name="Al",
        last_name="Pal",
    )


class TestResultExportServiceExport:
    """Tests for ResultExportService.export with a mocked session."""

    def test_returns_none_when_no_result(self):
        """Exporting a project without a cached result yields None."""
        session = MagicMock()
        query = MagicMock()
        query.first.return_value = None
        session.exec.return_value = query

        exported = ResultExportService(session).export(_project(), ExportFormat.CSV, ReportLang.EN)

        assert exported is None

    def test_builds_csv_export_file(self):
        """A populated project renders a named CSV attachment."""
        project = _project()
        user = _user()
        result_query = MagicMock()
        result_query.first.return_value = _calc_result(project.id)
        opinions_query = MagicMock()
        opinions_query.all.return_value = [(_opinion(project.id, user.id), user)]
        session = MagicMock()
        session.exec.side_effect = [result_query, opinions_query]

        exported = ResultExportService(session).export(project, ExportFormat.CSV, ReportLang.EN)

        assert exported is not None
        assert exported.media_type == "text/csv"
        assert exported.filename == "budget-2026-results.csv"
        assert b"Analyst" in exported.content
        assert b"Likert decision,Rather disagree" in exported.content

    def test_logs_generation_event(self):
        """A business log records the export tagged with its event name."""
        project = _project()
        user = _user()
        result_query = MagicMock()
        result_query.first.return_value = _calc_result(project.id)
        opinions_query = MagicMock()
        opinions_query.all.return_value = [(_opinion(project.id, user.id), user)]
        session = MagicMock()
        session.exec.side_effect = [result_query, opinions_query]

        with patch("api.services.export.result_export_service.logger") as mock_logger:
            ResultExportService(session).export(project, ExportFormat.PDF, ReportLang.EN)

        extra = mock_logger.info.call_args[1]["extra"]
        assert extra["event"] == "result_export_generated"
        assert isinstance(extra["duration_ms"], float)
        assert extra["duration_ms"] >= 0
