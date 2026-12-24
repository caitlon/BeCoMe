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

# On its own, and inside the two containers a field may hold text in.
SENT = (LONE_SURROGATE, [LONE_SURROGATE], {LONE_SURROGATE: LONE_SURROGATE})

FIELDS = sorted(
    ((model, field) for model in request_body_models() for field in model.model_fields),
    key=lambda pair: (pair[0].__name__, pair[1]),
)


@pytest.mark.parametrize(
    ("model", "field"), FIELDS, ids=[f"{model.__name__}.{field}" for model, field in FIELDS]
)
def test_a_lone_surrogate_is_refused(model: type[BaseModel], field: str):
    """
    GIVEN a field of a request body
    WHEN it is sent text with a lone surrogate, alone, in a list and in a mapping
    THEN validation refuses that field each time
    """
    for sent in SENT:
        with pytest.raises(ValidationError) as refusal:
            model.model_validate({field: sent})

        assert (field,) in {error["loc"][:1] for error in refusal.value.errors()}
