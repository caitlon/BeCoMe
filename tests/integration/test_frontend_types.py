"""The types of the frontend, compared with the schemas the API reads and answers with.

``frontend/src/types/api.ts`` is written by hand, and TypeScript believes it: a field the
API does not send is ``undefined`` at run time under a type that says it is there. This
module reads the types and the calls of ``frontend/src/lib/api.ts`` as text and compares
every answer and every JSON request body with the OpenAPI document, which is the source of
truth. A body written in place is read as a type named after its method, with the types of
the method's parameters.
The assistant's types are compared with their schemas, its request with the one call of
``assistant-api.ts``.

A type may leave out a field of the answer. An optional field (``name?``) may be null in the
frontend alone, because the app can meet an API deployed before the field was required.

A request type has no field its schema does not know, because the schemas refuse unknown
fields, and every field the schema requires is required in the type. Where the schema takes
a few strings only, the type names them.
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
# A JSON body: one name, or an object written in place.
SENT_BODY = re.compile(r"\bbody: JSON\.stringify\((?:(?P<name>\w+)|\{(?P<object>[^{}()]*)\})\)")
SHORTHAND_BODY = re.compile(r"[{,]\s*body\s*[,}]")
SIGNATURE = re.compile(r"^  (?:private )?(?:async )?(\w+)(?:<\w+>)?\((.*?)\): ", re.M | re.S)
# The forms of a parameter's type this module can compare: a name or a literal, or a union.
ONE_TYPE = r"(?:\w+(?:\[\])?|'[^']*')"
READABLE_TYPE = re.compile(rf"{ONE_TYPE}(?: \| {ONE_TYPE})*")
# The type names a parameter takes from outside api.ts, written out.
ALIASES = dict(
    re.findall(r"^export type (\w+) = (.+);", _source("i18n", "index.ts").replace('"', "'"), re.M)
)
END_OF_METHOD = "\n  }\n"
PRIMITIVES = {"string": {"string"}, "number": {"number", "integer"}, "boolean": {"boolean"}}

# Calls that read the answer themselves instead of naming its type in request<T>().
OTHER_CALLS = [("AuthResponse", "POST", "/auth/login"), ("User", "POST", "/users/me/photo")]
# The readers of a JSON body that belong to no one call: the pipeline of request<T>() and the
# body of an error. Any other reader is a call of OTHER_CALLS.
SHARED_READERS = 2
# The bodies that are no JSON: the login form and the photo.
FORM_BODIES = 2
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


def _signature(position: int) -> tuple[str, str]:
    """Return the name and the parameter list of the method around a place in the client."""
    head = CLIENT_TS[CLIENT_TS.rfind(END_OF_METHOD, 0, position) : position]
    signatures = SIGNATURE.findall(head)
    assert signatures, f"cannot read the method around {head[-200:]!r}"
    name, parameters = signatures[-1]
    return name, parameters.strip()


def _parameter(parameters: str, name: str, method_name: str) -> Field:
    """Read the type of one parameter, up to the end of the parameter.

    :raises AssertionError: If the parameter or the form of its type cannot be read.
    """
    declared = re.search(rf"(?:\A|,)\s*{name}(\??): (.+?)\s*(?:=[^,]*)?(?:,|\Z)", parameters, re.S)
    assert declared, f"{method_name}: cannot read the parameter {name}"
    ts_type = declared[2]
    assert READABLE_TYPE.fullmatch(ts_type), f"{method_name}: cannot read the type {ts_type!r}"
    parts = [ALIASES.get(part, part) for part in ts_type.split(" | ")]
    return Field(" | ".join(parts), bool(declared[1]))


def _written_fields(literal: str, parameters: str, method_name: str) -> dict[str, Field]:
    """Read an object written in place as fields, typed by the parameters of its method.

    :raises AssertionError: If an entry is no ``name`` or ``key: name``.
    """
    fields = {}
    for entry in filter(None, map(str.strip, literal.split(","))):
        pair = re.fullmatch(r"(\w+)(?:: (\w+))?", entry)
        assert pair, f"{method_name}: cannot read {entry!r} of a body"
        fields[pair[1]] = _parameter(parameters, pair[2] or pair[1], method_name)
    return fields


def _requests() -> tuple[list[tuple[str, str, str]], dict[str, dict[str, Field]]]:
    """Read the client's JSON bodies as (TypeScript type, method, path).

    :return: One tuple per body, and the fields of each body written in place, under the name
        of its method, which is its type in the tuple.
    :raises AssertionError: If a body has a form this module cannot read.
    """
    shorthand = SHORTHAND_BODY.search(CLIENT_TS) or SHORTHAND_BODY.search(ASSISTANT_CLIENT_TS)
    assert not shorthand, "write a body as body: value, so that it is counted"
    requests = []
    written = {}
    for call, method, path, options in _client_calls():
        sent = SENT_BODY.search(options)
        if not sent:
            continue
        method_name, parameters = _signature(call.start())
        if sent["name"]:
            body = _parameter(parameters, sent["name"], method_name)
            assert not body.optional, f"{method_name}: the body {sent['name']} is optional"
            requests.append((body.ts_type, method, path))
        else:
            written[method_name] = _written_fields(sent["object"], parameters, method_name)
            requests.append((method_name, method, path))
    bodies = len(re.findall(r"\bbody:", CLIENT_TS))
    assert bodies == len(requests) + FORM_BODIES, "a body of the client is not compared"
    return requests, written


INTERFACES = _interfaces()
CALLS = _calls()
REQUESTS, WRITTEN_BODIES = _requests()
# Every object type a comparison can meet.
OBJECTS = INTERFACES | WRITTEN_BODIES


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
    if ts_values[0] in OBJECTS:
        fields = OBJECTS[ts_values[0]]
        return found + _object_differences(fields, value, schemas, where, request=request)
    if _scalar_agrees(ts_values[0], literals, value, where, request=request):
        return found
    return [*found, f"{where}: {field.ts_type}, but the API {verb} {value}"]


def _object_differences(
    fields: dict[str, Field], value: Schema, schemas: Schema, where: str, *, request: bool
) -> list[str]:
    """List where the fields of an object type say something else than its schema."""
    known_fields = value.get("properties", {})
    found = []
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


def _scalar_agrees(
    ts_type: str, literals: set[str], value: Schema, where: str, *, request: bool
) -> bool:
    """Say whether a primitive type, or a union of string literals, fits its schema.

    The app may send fewer strings than the API takes, and no other. An answer is typed with
    exactly the strings the API can send.
    """
    kind = value.get("type")
    choices = value.get("enum")
    if not literals:
        return kind in PRIMITIVES.get(ts_type, set()) and not (request and choices)
    if request:
        return kind == "string" and literals <= set(choices or literals)
    known = VALUES_OF_PLAIN_STRINGS.get(where.rsplit(".", 1)[-1])
    return kind == "string" and literals == set(choices or known or ())


def _named(ts_type: str) -> set[str]:
    """Return the interfaces a type uses, those of its fields included."""
    names = {name for name in re.findall(r"\w+", ts_type) if name in OBJECTS}
    fields = [field for name in names for field in OBJECTS[name].values()]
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


@pytest.mark.parametrize(("ts_type", "method", "path"), REQUESTS, ids=str)
def test_request_type_matches_the_route(
    document: Schema, ts_type: str, method: str, path: str
) -> None:
    """Each body the client sends has a type that fits what its route reads."""
    # GIVEN
    schema = _body(document, method, path)

    # WHEN
    field = Field(ts_type, optional=False)
    schemas = document["components"]["schemas"]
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
    compared = set().union(*(_named(ts_type) for ts_type, _, _ in REQUESTS))
    compared |= _named(AssistantChatRequest.__name__)

    # THEN
    assert compared - WRITTEN_BODIES.keys() == requests
