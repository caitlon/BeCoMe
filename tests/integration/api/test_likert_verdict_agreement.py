"""Every place that shows the agreement verdict of a project shows the same one."""

import csv
import io

from pypdf import PdfReader

from api.assistant.agent.prompt import render_result
from api.assistant.views import ResultView
from api.services.export.labels import get_labels
from tests.integration.api.conftest import (
    auth_header,
    create_project,
    register_and_login,
    submit_opinion,
)


def test_a_midpoint_reads_as_the_lower_level_everywhere(client):
    """The page, the assistant, the report in both languages and the personal export agree."""
    # GIVEN a compromise whose centroid is 37.5 in decimals and a hair above it as a float
    token = register_and_login(client)
    project_id = create_project(client, token)["id"]
    submit_opinion(client, token, project_id, lower_bound=30.1, peak=39.2, upper_bound=43.2)
    headers = auth_header(token)
    result_url = f"/api/v1/projects/{project_id}/result"

    # WHEN
    result = client.get(result_url, headers=headers).json()
    reports = {
        lang: client.get(f"{result_url}/export?format=csv&lang={lang}", headers=headers)
        for lang in ("en", "cs")
    }
    pdf = client.get(f"{result_url}/export?format=pdf&lang=en", headers=headers).content
    [owned] = client.get("/api/v1/users/me/export", headers=headers).json()["owned_projects"]
    exported = owned["result"]

    # THEN
    assert (result["likert_value"], result["likert_decision"]) == (25, "Rather disagree")
    assert result["likert_upper_value"] == 50
    text = " ".join(" ".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages).split())
    assert 'lies exactly between "Rather disagree" (25) and "Neutral" (50).' in text
    prompt = render_result(ResultView.model_validate(result))
    assert "Likert reading: 25 (Rather disagree)" in prompt.splitlines()
    assert (exported["likert_value"], exported["likert_decision"]) == (25, "Rather disagree")
    for lang, report in reports.items():
        labels = get_labels(lang)
        rows = list(csv.reader(io.StringIO(report.content.decode("utf-8-sig"))))
        assert [labels.likert_decision, labels.likert_decisions[25]] in rows
