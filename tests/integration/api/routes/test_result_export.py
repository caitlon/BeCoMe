"""Tests for GET /api/v1/projects/{id}/result/export (PDF/CSV export)."""

from io import BytesIO

from fastapi import status
from pypdf import PdfReader

from api.services.export.theme import ReportTheme, get_palette
from tests.integration.api.conftest import (
    auth_header,
    create_project,
    join_project,
    register_and_login,
    submit_opinion,
)
from tests.shared.pdf_inspection import as_fractions, fill_colours


def _project_with_result(client, email: str, name: str = "Budget Case") -> tuple[str, str]:
    """Register a user, create a project, and submit one opinion to compute a result.

    :param client: Test client.
    :param email: Email to register the owner under.
    :param name: Project name.
    :return: The owner's token and the project id.
    """
    token = register_and_login(client, email)
    project = create_project(client, token, name)
    submit_opinion(client, token, project["id"], 20.0, 50.0, 80.0, "Lead")
    return token, project["id"]


class TestResultExport:
    """Tests for the per-project result export endpoint."""

    def test_csv_export_returns_attachment(self, client):
        """CSV export streams text/csv as a named attachment with the data."""
        token, project_id = _project_with_result(client, "csv@example.com")

        response = client.get(
            f"/api/v1/projects/{project_id}/result/export?format=csv",
            headers=auth_header(token),
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.headers["content-type"].startswith("text/csv")
        disposition = response.headers["content-disposition"]
        assert "attachment" in disposition
        assert "budget-case-results.csv" in disposition
        text = response.content.decode("utf-8-sig")
        assert "Expert" in text
        assert "Lead" in text

    def test_pdf_export_returns_pdf(self, client):
        """PDF export streams application/pdf with the PDF magic header."""
        token, project_id = _project_with_result(client, "pdf@example.com")

        response = client.get(
            f"/api/v1/projects/{project_id}/result/export?format=pdf",
            headers=auth_header(token),
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.headers["content-type"].startswith("application/pdf")
        assert response.content.startswith(b"%PDF")
        assert "attachment" in response.headers["content-disposition"]

    def test_the_report_reads_the_level_from_the_stored_max_error(self, client):
        """The badge says what the stored Δmax reads as, not the best level.

        Opinions of 10, 30 and 90 put the mean at 43.33 and the median at 30, a Δmax of
        6.67 on a scale of 100: above the bound of high agreement, within the moderate one.
        """
        # GIVEN three opinions whose mean and median lie apart
        token = register_and_login(client, "admin@example.com")
        project = create_project(client, token)
        second, _ = join_project(client, token, project["id"], "expert1@example.com")
        third, _ = join_project(client, token, project["id"], "expert2@example.com")
        for author, value in ((token, 10.0), (second, 30.0), (third, 90.0)):
            submit_opinion(client, author, project["id"], value, value, value)

        # WHEN the report is exported
        response = client.get(
            f"/api/v1/projects/{project['id']}/result/export?format=pdf",
            headers=auth_header(token),
        )

        # THEN it carries the moderate level
        assert response.status_code == status.HTTP_200_OK
        pages = PdfReader(BytesIO(response.content)).pages
        text = " ".join(page.extract_text() for page in pages)
        assert "Moderate Confidence" in text
        assert "High Confidence" not in text

    def test_czech_csv_uses_localized_labels(self, client):
        """Requesting lang=cs localizes the CSV column headers."""
        token, project_id = _project_with_result(client, "czech@example.com")

        response = client.get(
            f"/api/v1/projects/{project_id}/result/export?format=csv&lang=cs",
            headers=auth_header(token),
        )

        assert response.status_code == status.HTTP_200_OK
        assert "Pozice" in response.content.decode("utf-8-sig")

    def test_export_requires_authentication(self, client):
        """An unauthenticated export request is rejected."""
        _, project_id = _project_with_result(client, "auth@example.com")

        response = client.get(f"/api/v1/projects/{project_id}/result/export?format=csv")

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_non_member_cannot_export(self, client):
        """A user who is not a project member cannot export its result."""
        _, project_id = _project_with_result(client, "owner@example.com")
        outsider = register_and_login(client, "outsider@example.com")

        response = client.get(
            f"/api/v1/projects/{project_id}/result/export?format=csv",
            headers=auth_header(outsider),
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_export_without_result_returns_404(self, client):
        """Exporting a project that has no computed result returns 404."""
        token = register_and_login(client, "noresult@example.com")
        project = create_project(client, token, "Empty Project")

        response = client.get(
            f"/api/v1/projects/{project['id']}/result/export?format=csv",
            headers=auth_header(token),
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_invalid_format_is_rejected(self, client):
        """An unsupported format value fails request validation."""
        token, project_id = _project_with_result(client, "badformat@example.com")

        response = client.get(
            f"/api/v1/projects/{project_id}/result/export?format=xml",
            headers=auth_header(token),
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_dark_theme_is_actually_rendered_dark(self, client):
        """The theme parameter changes the document, not just the request.

        Comparing the two responses byte for byte would pass without any
        implementation at all: the generation timestamp goes into the report, so
        two identical requests already differ. This reads the colour back out.
        """
        token, project_id = _project_with_result(client, "themed@example.com")

        response = client.get(
            f"/api/v1/projects/{project_id}/result/export?format=pdf&theme=dark",
            headers=auth_header(token),
        )

        assert response.status_code == status.HTTP_200_OK
        dark_background = as_fractions(get_palette(ReportTheme.DARK).background)
        assert dark_background in fill_colours(response.content)

    def test_theme_defaults_to_light(self, client):
        """Omitting the theme yields the printable report, not a guess."""
        token, project_id = _project_with_result(client, "notheme@example.com")

        response = client.get(
            f"/api/v1/projects/{project_id}/result/export?format=pdf",
            headers=auth_header(token),
        )

        assert response.status_code == status.HTTP_200_OK
        dark_background = as_fractions(get_palette(ReportTheme.DARK).background)
        assert dark_background not in fill_colours(response.content)

    def test_invalid_theme_is_rejected(self, client):
        """An unsupported theme value fails request validation."""
        token, project_id = _project_with_result(client, "badtheme@example.com")

        response = client.get(
            f"/api/v1/projects/{project_id}/result/export?format=pdf&theme=blue",
            headers=auth_header(token),
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_the_download_is_not_cached_anywhere(self, client):
        """The report carries expert names and their estimates, so nothing stores it.

        Without a header the decision is left to whatever sits in front of the API
        and to the browser's own disk cache. Every other response here goes the same
        way, but this one is a file with names in it that a person downloads and
        forwards; the endpoint should say so rather than leave it implied.
        """
        token, project_id = _project_with_result(client, "nocache@example.com")

        response = client.get(
            f"/api/v1/projects/{project_id}/result/export?format=pdf",
            headers=auth_header(token),
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.headers["cache-control"] == "no-store"
