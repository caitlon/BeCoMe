"""The types of the frontend, compared with the schemas the API reads and answers with.

``frontend/src/types/api.ts`` is written by hand, and TypeScript believes it: a field the
API does not send is ``undefined`` at run time under a type that says it is there. This
module reads the types and the calls of ``frontend/src/lib/api.ts`` as text and compares
every answer and every request body with the OpenAPI document, which is the source of truth.
The assistant's types are compared with their schemas, its request with the one call of
``assistant-api.ts``.

A type may leave out a field of the answer. An optional field (``name?``) may be null in the
frontend alone, because the app can meet an API deployed before the field was required.

A request type has no field its schema does not know, because the schemas refuse unknown
fields, and every field the schema requires is required in the type.
"""

import re
from pathlib import Path
from typing import Any, NamedTuple, get_args

import pytest

from api.config import Settings
from api.db.models import MemberRole
from api.main import create_app
from api.schemas.assistant import (
    AssistantChatRequest,
    AssistantChatResponse,
    AssistantConfigResponse,
)

FRONTEND_SRC = Path(__file__).parent.parent.parent / "frontend" / "src"
COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)


def _source(*parts: str) -> str:
    """Read a source file of the frontend without its comments."""
    return COMMENT.sub("", FRONTEND_SRC.joinpath(*parts).read_text(encoding="utf-8"))


TYPES_TS = _source("types", "api.ts")
CLIENT_TS = _source("lib", "api.ts")
ASSISTANT_CLIENT_TS = _source("components", "assistant", "assistant-api.ts")

INTERFACE = re.compile(r"^export interface (\w+)(?: extends (\w+))? \{\n(.*?)^\}", re.M | re.S)
FIELD = re.compile(r"  (\w+)(\??): (.+);")
CALL = re.compile(r"this\.request<(?P<type>.+?)>\(\s*(?P<quote>['`])(?P<path>.+?)(?P=quote)")
SENT_BODY = re.compile(r"\bbody: JSON\.stringify\((\w+)\)")
END_OF_METHOD = "\n  }\n"
PRIMITIVES = {"string": {"string"}, "number": {"number", "integer"}, "boolean": {"boolean"}}

# Calls that read the answer themselves instead of naming its type in request<T>().
OTHER_CALLS = [("AuthResponse", "POST", "/auth/login"), ("User", "POST", "/users/me/photo")]
# The readers of a JSON body that belong to no one call: the pipeline of request<T>() and the
# body of an error. Any other reader is a call of OTHER_CALLS.
SHARED_READERS = 2
# Request types the client's text does not name at their call: the type, the method and path,
# and the field of the body that holds it.
NESTED_REQUESTS = [("ProjectDisposition[]", "DELETE", "/users/me", "project_dispositions")]
# Bodies that are no type of api.ts: the login form, the photo, and the objects written in
# place for forgot-password, reset-password, verify-email, resend-verification, the deletion
# of an account, an invitation and a transfer of ownership.
UNTYPED_BODIES = 9
# Calls with no answer to compare: an ignored one, and the export that is saved as it comes.
OPAQUE = {"void", "Record<string, unknown>"}
# The routes of the assistant are absent from the document while the assistant is off.
ASSISTANT_ANSWERS = [AssistantConfigResponse, AssistantChatResponse]
# What the app sends under a name that does not end in Input.
SENT_TYPES = {"ProjectDisposition", "ChatTurn", "AssistantChatRequest"}
# What the app sends, and the shape of an error.
NOT_ANSWERS = SENT_TYPES | {"ApiError"}
# Fields the schemas declare as plain strings, with the values the API takes them from.
VALUES_OF_PLAIN_STRINGS = {
    "role": {role.value for role in MemberRole},
    "mode": set(get_args(Settings.model_fields["assistant_mode"].annotation)),
}

Schema = dict[str, Any]


class Field(NamedTuple):
    """The type of a field as written in TypeScript, and whether the field is optional."""

    ts_type: str
    optional: bool


def _interfaces() -> dict[str, dict[str, Field]]:
    """Read each exported interface as its fields.

    :return: The fields by name, for each interface by name.
    :raises AssertionError: If a line or an export has a form this module cannot read, so
        that nothing drops out of the comparison.
    """
    interfaces: dict[str, dict[str, Field]] = {}
    for name, parent, body in INTERFACE.findall(TYPES_TS):
        fields = dict(interfaces[parent]) if parent else {}
        for line in filter(str.strip, body.splitlines()):
            field = FIELD.fullmatch(line.rstrip())
            assert field, f"{name}: cannot read the line {line!r}"
            fields[field[1]] = Field(field[3], bool(field[2]))
        interfaces[name] = fields
    exports = re.findall(r"^export .*", TYPES_TS, re.M)
    assert len(exports) == len(interfaces), f"an export is no plain interface: {exports}"
    return interfaces


def _client_calls() -> list[tuple[re.Match[str], str, str, str]]:
    """Read each request<T>() call of the client.

    :return: For each call its match, method, path and the text of the options it passes.
    :raises AssertionError: If a call has a form this module cannot read.
    """
    written = re.findall(r"this\s*\.request(?:Json)?\b(?!<T>\()", CLIENT_TS)
    calls = []
    for call in CALL.finditer(CLIENT_TS):
        rest = CLIENT_TS[call.end() : CLIENT_TS.index(END_OF_METHOD, call.end())]
        options = rest.split("this.request")[0]
        method = re.search(r"\bmethod: ['\"]([A-Z]+)['\"]", options)
        path = re.sub(r"(?<!/)\$\{\w+\}", "", call["path"])
        path = re.sub(r"\$\{\w+\}", "{}", path)
        calls.append((call, method[1] if method else "GET", path, options))
    assert calls, "no call was read"
    assert len(calls) == len(written), "a call of the client has a form this test cannot read"
    return calls


def _calls() -> list[tuple[str, str, str]]:
    """Read the client's answers as (TypeScript type, method, path), without the opaque ones.

    :return: One tuple per call.
    :raises AssertionError: If a call reads its own answer and is not listed.
    """
    readers = len(re.findall(r"\.json\(\)", CLIENT_TS))
    assert readers == SHARED_READERS + len(OTHER_CALLS), "list a new reader in OTHER_CALLS"
    calls = [(call["type"], method, path) for call, method, path, _ in _client_calls()]
    return [call for call in calls if call[0] not in OPAQUE] + OTHER_CALLS


def _requests() -> list[tuple[str, str, str, str | None]]:
    """Read the client's request bodies as (TypeScript type, method, path, field of the body).

    :return: One tuple per typed body; the field is None when the type is the whole body.
    :raises AssertionError: If a body has a form this module cannot read.
    """
    requests: list[tuple[str, str, str, str | None]] = []
    for call, method, path, options in _client_calls():
        if sent := SENT_BODY.search(options):
            head = CLIENT_TS[CLIENT_TS.rfind(END_OF_METHOD, 0, call.start()) : call.start()]
            declared = re.search(rf"\b{sent[1]}: ([\w\[\]]+)", head)
            assert declared, f"{method} {path}: cannot read the type of {sent[1]}"
            requests.append((declared[1], method, path, None))
    bodies = len(re.findall(r"\bbody:", CLIENT_TS))
    assert bodies == len(requests) + UNTYPED_BODIES, "a body of the client is not compared"
    return requests + NESTED_REQUESTS


INTERFACES = _interfaces()
CALLS = _calls()
REQUESTS = _requests()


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


def _body(document: Schema, method: str, path: str) -> Schema:
    """Return the schema of the JSON body a route reads."""
    content = document["paths"][f"/api/v1{path}"][method.lower()]["requestBody"]["content"]
    schema: Schema = content["application/json"]["schema"]
    return schema


def _resolve(schema: Schema, schemas: Schema) -> Schema:
    """Follow a reference to the schema it names."""
    resolved: Schema = schemas[schema["$ref"].split("/")[-1]] if "$ref" in schema else schema
    return resolved


def _differences(
    field: Field, schema: Schema, schemas: Schema, where: str, *, request: bool = False
) -> list[str]:
    """List where a TypeScript type says something else than the schema of the value.

    :param field: The type as written in the frontend.
    :param schema: The schema of the same value in the API.
    :param schemas: The schemas a reference can name.
    :param where: The place of the value, for the message.
    :param request: Whether the app sends the value, instead of the API.
    :return: One line per difference, empty when they agree.
    """
    options = [_resolve(o, schemas) for o in _resolve(schema, schemas).get("anyOf", [schema])]
    values = [option for option in options if option.get("type") != "null"]
    assert len(values) == 1, f"{where}: this test cannot compare a union: {schema}"
    value = values[0]
    kind = value.get("type")
    parts = field.ts_type.split(" | ")
    ts_values = [part for part in parts if part != "null"]
    literals = {part.strip("'") for part in ts_values if part.startswith("'")}

    found = []
    verb = "takes" if request else "sends"
    takes_null = len(values) < len(options)
    if request:
        if "null" in parts and not takes_null:
            found.append(f"{where}: the API does not take null")
    elif takes_null and "null" not in parts:
        found.append(f"{where}: the API can send null")
    elif not takes_null and "null" in parts and not field.optional:
        found.append(f"{where}: the API never sends null")
    if len(ts_values) > max(len(literals), 1):
        return [*found, f"{where}: {field.ts_type}, but the API {verb} one kind of value"]
    if ts_values[0].endswith("[]"):
        if kind != "array":
            return [*found, f"{where}: {field.ts_type}, but the API {verb} {kind}"]
        item = Field(ts_values[0][:-2], optional=False)
        inside = _differences(item, value["items"], schemas, f"{where}[]", request=request)
        return found + inside
    if ts_values[0] in INTERFACES:
        known_fields = value.get("properties", {})
        fields = INTERFACES[ts_values[0]]
        if request:
            found += [
                f"{where}.{name}: the API requires it"
                for name in value.get("required", [])
                if name not in fields or fields[name].optional
            ]
        for name, inner in fields.items():
            place = f"{where}.{name}"
            if name in known_fields:
                found += _differences(inner, known_fields[name], schemas, place, request=request)
            else:
                found.append(f"{place}: the API does not {'take' if request else 'send'} it")
        return found
    if literals:
        known = VALUES_OF_PLAIN_STRINGS.get(where.rsplit(".", 1)[-1])
        agrees = kind == "string" and literals == set(value.get("enum") or known or ())
    else:
        agrees = kind in PRIMITIVES.get(ts_values[0], set())
    return found if agrees else [*found, f"{where}: {field.ts_type}, but the API {verb} {value}"]


def _named(ts_type: str) -> set[str]:
    """Return the interfaces a type uses, those of its fields included."""
    names = {name for name in re.findall(r"\w+", ts_type) if name in INTERFACES}
    fields = [field for name in names for field in INTERFACES[name].values()]
    return names.union(*(_named(field.ts_type) for field in fields))


@pytest.mark.parametrize(("ts_type", "method", "path"), CALLS, ids=str)
def test_answer_type_matches_the_route(
    document: Schema, ts_type: str, method: str, path: str
) -> None:
    """Each call of the client names a type that fits the answer of its route."""
    # GIVEN
    schema = _answer(document, method, path)

    # WHEN
    field = Field(ts_type, optional=False)
    found = _differences(field, schema, document["components"]["schemas"], ts_type)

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
    field = Field(model.__name__, optional=False)
    found = _differences(field, schema, schema.get("$defs", {}), model.__name__)

    # THEN
    assert found == []


def test_every_answer_type_is_compared() -> None:
    """A type that no call names is dead or belongs to a call this module does not know."""
    # GIVEN
    answers = {
        name for name in INTERFACES if name not in NOT_ANSWERS and not name.endswith("Input")
    }

    # WHEN
    compared = set().union(*(_named(ts_type) for ts_type, _, _ in CALLS))
    compared |= set().union(*(_named(model.__name__) for model in ASSISTANT_ANSWERS))

    # THEN
    assert compared == answers


@pytest.mark.parametrize(("ts_type", "method", "path", "key"), REQUESTS, ids=str)
def test_request_type_matches_the_route(
    document: Schema, ts_type: str, method: str, path: str, key: str | None
) -> None:
    """Each body the client sends has a type that fits what its route reads."""
    # GIVEN
    schemas = document["components"]["schemas"]
    schema = _body(document, method, path)
    if key:
        schema = _resolve(schema, schemas)["properties"][key]

    # WHEN
    field = Field(ts_type, optional=False)
    found = _differences(field, schema, schemas, ts_type, request=True)

    # THEN
    assert found == []


def test_assistant_request_matches_its_schema() -> None:
    """The one body of the assistant's client has a type that fits its schema."""
    # GIVEN
    bodies = re.findall(r"\bbody: (.+?),?$", ASSISTANT_CLIENT_TS, re.M)
    assert bodies == ["JSON.stringify(request)"]
    assert "request: AssistantChatRequest," in ASSISTANT_CLIENT_TS
    schema = AssistantChatRequest.model_json_schema()

    # WHEN
    field = Field(AssistantChatRequest.__name__, optional=False)
    found = _differences(field, schema, schema["$defs"], field.ts_type, request=True)

    # THEN
    assert found == []


def test_every_request_type_is_compared() -> None:
    """A request type that no call sends is dead or belongs to a call this module misses."""
    # GIVEN
    requests = SENT_TYPES | {name for name in INTERFACES if name.endswith("Input")}

    # WHEN
    compared = set().union(*(_named(ts_type) for ts_type, _, _, _ in REQUESTS))
    compared |= _named(AssistantChatRequest.__name__)

    # THEN
    assert compared == requests
