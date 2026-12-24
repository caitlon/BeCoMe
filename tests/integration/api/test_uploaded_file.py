"""A multipart form may send a file where text belongs.

Such a request is refused with an ordinary 422 that quotes the file name of the upload, and
nothing of the file's content or of the object that holds it.
"""

import pytest

from tests.shared.helpers import DEFAULT_TEST_PASSWORD


@pytest.mark.parametrize("field", ["username", "password"])
def test_a_file_as_a_login_field_is_named_by_its_file_name(client, field):
    """The answer is the usual one for a value that is not a string."""
    # GIVEN
    fields = {"username": "a@example.com", "password": DEFAULT_TEST_PASSWORD}
    del fields[field]

    # WHEN
    response = client.post(
        "/api/v1/auth/login",
        data=fields,
        files={field: ("photo.png", b"file content", "image/png")},
    )

    # THEN
    assert response.status_code == 422
    assert response.json() == {
        "detail": [
            {
                "type": "string_type",
                "loc": ["body", field],
                "msg": "Input should be a valid string",
                "input": "photo.png",
            }
        ]
    }
