"""The answer types of the frontend, compared with the schemas the API answers with.

``frontend/src/types/api.ts`` is written by hand, and TypeScript believes it: a field the
API does not send is ``undefined`` at run time under a type that says it is there. This
module reads the types and the calls of ``frontend/src/lib/api.ts`` as text and compares
every answer with the OpenAPI document, which is the source of truth.

A type may leave out a field of the answer. An optional field (``name?``) may be null in the
frontend alone, because the app can meet an API deployed before the field was required.
"""

import re
from pathlib import Path
from typing import Any

import pytest

from api.main import create_app
from api.schemas.assistant import AssistantChatResponse, AssistantConfigResponse

FRONTEND_SRC = Path(__file__).parent.parent.parent / "frontend" / "src"
TYPES_TS = (FRONTEND_SRC / "types" / "api.ts").read_text(encoding="utf-8")
CLIENT_TS = (FRONTEND_SRC / "lib" / "api.ts").read_text(encoding="utf-8")

INTERFACE = re.compile(r"^export interface (\w+)(?: extends (\w+))? \{\n(.*?)^\}", re.M | re.S)
FIELD = re.compile(r"^  (\w+)(\??): (.+);$", re.M)
CALL = re.compile(
    r"this\.request<(?P<type>.+?)>\(\s*(?P<quote>['`])(?P<path>.+?)(?P=quote)"
    r"(?:,\s*\{\s*method: '(?P<method>[A-Z]+)')?"
)
PRIMITIVES = {"string": {"string"}, "number": {"number", "integer"}, "boolean": {"boolean"}}

# Calls that read the answer themselves instead of naming its type in request<T>().
OTHER_CALLS = [("AuthResponse", "POST", "/auth/login"), ("User", "POST", "/users/me/photo")]
# The routes of the assistant are absent from the document while the assistant is off.
ASSISTANT_ANSWERS = [AssistantConfigResponse, AssistantChatResponse]
# What the app sends, and the shape of an error.
NOT_ANSWERS = {"ProjectDisposition", "ChatTurn", "AssistantChatRequest", "ApiError"}

Schema = dict[str, Any]


def _interfaces() -> dict[str, dict[str, str]]:
    """Read each exported interface as its field names with their TypeScript types.

    An optional field loses its ``| null``, see the module's docstring.
    """
    interfaces: dict[str, dict[str, str]] = {}
    for name, parent, body in INTERFACE.findall(TYPES_TS):
        fields = {
            field: ts_type.removesuffix(" | null") if optional else ts_type
            for field, optional, ts_type in FIELD.findall(body)
        }
        interfaces[name] = {**interfaces.get(parent, {}), **fields}
    return interfaces


def _calls() -> list[tuple[str, str, str]]:
    """Read the client's calls as (TypeScript type, method, path), without those typed void."""
    calls = []
    for call in CALL.finditer(CLIENT_TS):
        path = re.sub(r"(?<!/)\$\{\w+\}", "", call["path"])
        calls.append((call["type"], call["method"] or "GET", re.sub(r"\$\{\w+\}", "{}", path)))
    return [call for call in calls if call[0] != "void"] + OTHER_CALLS


INTERFACES = _interfaces()
CALLS = _calls()


@pytest.fixture(scope="module")
def document() -> Schema:
    """Build the OpenAPI document with the parameter names taken out of its paths."""
    document = create_app().openapi()
    document["paths"] = {
        re.sub(r"\{\w+\}", "{}", path): item for path, item in document["paths"].items()
    }
    return document


def _answer(document: Schema, method: str, path: str) -> Schema:
    """Return the schema of the successful JSON answer of a route."""
    responses = document["paths"][f"/api/v1{path}"][method.lower()]["responses"]
    success = next(response for status, response in responses.items() if status.startswith("2"))
    schema: Schema = success["content"]["application/json"]["schema"]
    return schema


def _resolve(schema: Schema, schemas: Schema) -> Schema:
    """Follow a reference to the schema it names."""
    resolved: Schema = schemas[schema["$ref"].split("/")[-1]] if "$ref" in schema else schema
    return resolved


def _differences(ts_type: str, schema: Schema, schemas: Schema, where: str) -> list[str]:
    """List where a TypeScript type says something else than the schema of the answer.

    :param ts_type: The type as written in the frontend.
    :param schema: The schema of the same value in the API.
    :param schemas: The schemas a reference can name.
    :param where: The place of the value, for the message.
    :return: One line per difference, empty when they agree.
    """
    options = [_resolve(o, schemas) for o in _resolve(schema, schemas).get("anyOf", [schema])]
    values = [option for option in options if option.get("type") != "null"]
    ts_values = [part for part in ts_type.split(" | ") if part != "null"]
    assert len(values) == 1, f"{where}: this test cannot compare a union: {schema}"
    value = values[0]
    kind = value.get("type")

    found = []
    if ("null" in ts_type.split(" | ")) != (len(values) < len(options)):
        found.append(f"{where}: only one side says it can be null")
    if ts_values[0].endswith("[]"):
        if kind != "array":
            return [*found, f"{where}: {ts_type}, but the API sends {kind}"]
        return found + _differences(ts_values[0][:-2], value["items"], schemas, f"{where}[]")
    if ts_values[0] in INTERFACES:
        sent = value.get("properties", {})
        for field, field_type in INTERFACES[ts_values[0]].items():
            if field in sent:
                found += _differences(field_type, sent[field], schemas, f"{where}.{field}")
            else:
                found.append(f"{where}.{field}: the API does not send it")
        return found
    if ts_values[0].startswith("'"):
        literals = {part.strip("'") for part in ts_values}
        agrees = kind == "string" and literals == set(value.get("enum", literals))
    else:
        agrees = len(ts_values) == 1 and kind in PRIMITIVES.get(ts_values[0], set())
    return found if agrees else [*found, f"{where}: {ts_type}, but the API sends {value}"]


def _named(ts_type: str) -> set[str]:
    """Return the interfaces a type uses, those of its fields included."""
    names = {name for name in re.findall(r"\w+", ts_type) if name in INTERFACES}
    return names.union(*(_named(field) for name in names for field in INTERFACES[name].values()))


@pytest.mark.parametrize(
    ("ts_type", "method", "path"),
    [call for call in CALLS if _named(call[0])],
    ids=lambda value: str(value),
)
def test_answer_type_matches_the_route(
    document: Schema, ts_type: str, method: str, path: str
) -> None:
    """Each call of the client names a type that fits the answer of its route."""
    # GIVEN
    schema = _answer(document, method, path)

    # WHEN
    found = _differences(ts_type, schema, document["components"]["schemas"], ts_type)

    # THEN
    assert found == []


@pytest.mark.parametrize("model", ASSISTANT_ANSWERS, ids=lambda model: model.__name__)
def test_assistant_type_matches_its_schema(
    model: type[AssistantConfigResponse] | type[AssistantChatResponse],
) -> None:
    """The assistant's answers have types of the same name."""
    # GIVEN
    schema = model.model_json_schema(mode="serialization")

    # WHEN
    found = _differences(model.__name__, schema, schema.get("$defs", {}), model.__name__)

    # THEN
    assert found == []


def test_every_call_and_every_type_is_compared() -> None:
    """A call or a type this module cannot read must not drop out in silence."""
    # GIVEN
    written = [t for t in re.findall(r"this\.request<(.+?)>\(", CLIENT_TS) if t != "T"]
    answers = {
        name for name in INTERFACES if name not in NOT_ANSWERS and not name.endswith("Input")
    }

    # WHEN
    compared = set().union(*(_named(ts_type) for ts_type, _, _ in CALLS))
    compared |= set().union(*(_named(model.__name__) for model in ASSISTANT_ANSWERS))

    # THEN
    assert len(CALL.findall(CLIENT_TS)) == len(written)
    assert answers, "no interface was read"
    assert compared == answers
