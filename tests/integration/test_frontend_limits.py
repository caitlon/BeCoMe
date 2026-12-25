"""Regression tests for form limits that the frontend mirrors from the API.

The create-project form validates the description length in the browser before
the request is sent. That limit is a hand-copied number in
frontend/src/components/modals/CreateProjectModal.tsx, and nothing ties it to
the max_length of the API schema, so the two drifted once (form 1000, API 2000)
and the form refused input the API accepts. This module reads the constant from
the TypeScript file as text and compares it with the field metadata of the
schemas, which are the source of truth.

The greatest scale bound of the same form is compared with the ge and le of the
scale fields in the same way.
"""

import re
from pathlib import Path

import pytest
from annotated_types import Ge, Le, MaxLen

from api.schemas.project import ProjectCreate, ProjectUpdate

CREATE_PROJECT_MODAL_TS = (
    Path(__file__).parent.parent.parent
    / "frontend"
    / "src"
    / "components"
    / "modals"
    / "CreateProjectModal.tsx"
)
DESCRIPTION_MAX_LENGTH_PATTERN = re.compile(r"\bDESCRIPTION_MAX_LENGTH\s*=\s*(\d+)\b")
SCALE_BOUND_MAX_PATTERN = re.compile(r"\bSCALE_BOUND_MAX\s*=\s*(\d[\d.e+]*)\b")


def _frontend_description_max_length() -> int:
    """Read DESCRIPTION_MAX_LENGTH out of CreateProjectModal.tsx.

    :return: The number the form validates the description against.
    :raises AssertionError: If the constant is missing or renamed, so the pin cannot go
        quiet.
    """
    match = DESCRIPTION_MAX_LENGTH_PATTERN.search(
        CREATE_PROJECT_MODAL_TS.read_text(encoding="utf-8")
    )
    assert match is not None, (
        f"DESCRIPTION_MAX_LENGTH = <n> not found in {CREATE_PROJECT_MODAL_TS}; "
        "update this test if the constant was renamed or moved"
    )
    return int(match.group(1))


def _schema_max_length(model: type[ProjectCreate] | type[ProjectUpdate]) -> int:
    """Read the max_length of the description field from the schema metadata.

    :param model: The request schema to inspect.
    :return: The maximum length the schema accepts for the description.
    """
    limits = [
        m.max_length for m in model.model_fields["description"].metadata if isinstance(m, MaxLen)
    ]
    assert len(limits) == 1, f"{model.__name__}.description has no single max_length: {limits}"
    return limits[0]


def _frontend_scale_bound_max() -> float:
    """Read SCALE_BOUND_MAX out of CreateProjectModal.tsx.

    :return: The greatest magnitude the form accepts for a scale bound.
    :raises AssertionError: If the constant is missing or renamed, so the pin cannot go
        quiet.
    """
    match = SCALE_BOUND_MAX_PATTERN.search(CREATE_PROJECT_MODAL_TS.read_text(encoding="utf-8"))
    assert match is not None, (
        f"SCALE_BOUND_MAX = <n> not found in {CREATE_PROJECT_MODAL_TS}; "
        "update this test if the constant was renamed or moved"
    )
    return float(match.group(1))


def _schema_bounds(
    model: type[ProjectCreate] | type[ProjectUpdate], field: str
) -> tuple[object, object]:
    """Read the ge and le of a scale field from the schema metadata.

    :param model: The request schema to inspect.
    :param field: The name of the scale field.
    :return: The smallest and the greatest value the schema accepts for the field.
    """
    metadata = model.model_fields[field].metadata
    lower = [m.ge for m in metadata if isinstance(m, Ge)]
    upper = [m.le for m in metadata if isinstance(m, Le)]
    assert len(lower) == 1 and len(upper) == 1, f"{model.__name__}.{field}: {metadata}"
    return lower[0], upper[0]


@pytest.mark.parametrize("model", [ProjectCreate, ProjectUpdate])
def test_description_limit_of_create_form_matches_api_schema(
    model: type[ProjectCreate] | type[ProjectUpdate],
) -> None:
    """The form's description limit equals the API schema's max_length."""
    assert _frontend_description_max_length() == _schema_max_length(model)


@pytest.mark.parametrize("field", ["scale_min", "scale_max"])
@pytest.mark.parametrize("model", [ProjectCreate, ProjectUpdate])
def test_scale_limit_of_create_form_matches_api_schema(
    model: type[ProjectCreate] | type[ProjectUpdate], field: str
) -> None:
    """The form's scale limit equals the API schema's ge and le, sign aside."""
    limit = _frontend_scale_bound_max()

    assert _schema_bounds(model, field) == (-limit, limit)
