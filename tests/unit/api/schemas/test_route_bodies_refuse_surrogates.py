"""No request body lets a lone surrogate through, so none reaches the database or the hash.

A JSON body may hold half of a UTF-16 pair (``\\ud800``), which UTF-8 has no bytes for: storing,
hashing or logging it fails. Pydantic reads the text of a string field with a constraint, such as
a length limit, and refuses it. It takes a plain ``str`` as it is, so a new text field without a
limit fails here.
"""

import pytest
from pydantic import BaseModel, ValidationError

from tests.unit.api.schemas.test_route_bodies_forbid_extra import request_body_models

LONE_SURROGATE = "A\ud800"

# The token reader refuses any text that is no token, this one too, with the usual 401.
ACCEPTED = {("RefreshTokenRequest", "refresh_token")}

FIELDS = sorted(
    (
        (model, field)
        for model in request_body_models()
        for field in model.model_fields
        if (model.__name__, field) not in ACCEPTED
    ),
    key=lambda pair: (pair[0].__name__, pair[1]),
)


@pytest.mark.parametrize(
    ("model", "field"), FIELDS, ids=[f"{model.__name__}.{field}" for model, field in FIELDS]
)
def test_a_lone_surrogate_is_refused(model: type[BaseModel], field: str):
    """
    GIVEN a field of a request body
    WHEN it is sent text with a lone surrogate
    THEN validation refuses that field
    """
    with pytest.raises(ValidationError) as refusal:
        model.model_validate({field: LONE_SURROGATE})

    assert (field,) in {error["loc"][:1] for error in refusal.value.errors()}


def test_the_exception_is_still_one():
    """
    GIVEN the one field left out above
    WHEN it is sent text with a lone surrogate
    THEN it accepts it, so an entry that is no longer needed fails here
    """
    accepted = {
        (model.__name__, field)
        for model in request_body_models()
        for field in model.model_fields
        if (model.__name__, field) in ACCEPTED
        and model.model_validate({field: LONE_SURROGATE}) is not None
    }

    assert accepted == ACCEPTED
