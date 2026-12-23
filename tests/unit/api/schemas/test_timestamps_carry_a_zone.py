"""A schema may hold a timestamp only as pydantic's ``AwareDatetime``.

A plain ``datetime`` field takes a value without an offset and sends it as it is, which breaks
the ``date-time`` format the OpenAPI document declares.
"""

import importlib
import pkgutil
from collections.abc import Iterator
from datetime import datetime
from typing import Any, get_args

import pytest
from pydantic import AwareDatetime, BaseModel, create_model

import api.schemas


def _types(annotation: Any) -> Iterator[Any]:
    """Yield an annotation and every type inside it, at any depth."""
    yield annotation
    for argument in get_args(annotation):
        yield from _types(argument)


def _fields_holding(kind: Any, models: list[type[BaseModel]]) -> list[str]:
    """Name the fields of the models whose annotation contains a type."""
    return [
        f"{model.__name__}.{name}"
        for model in models
        for name, field in model.model_fields.items()
        if any(found is kind for found in _types(field.annotation))
    ]


def _schema_models() -> list[type[BaseModel]]:
    """Collect every pydantic model defined in a module of ``api.schemas``."""
    modules = [
        importlib.import_module(info.name)
        for info in pkgutil.iter_modules(api.schemas.__path__, "api.schemas.")
    ]
    return [
        value
        for module in modules
        for value in vars(module).values()
        if isinstance(value, type)
        and issubclass(value, BaseModel)
        and value.__module__ == module.__name__
    ]


def test_no_schema_holds_a_plain_datetime():
    """
    GIVEN every model under api/schemas
    WHEN the types of its fields are read
    THEN timestamps are AwareDatetime and none is a plain datetime
    """
    models = _schema_models()

    assert _fields_holding(AwareDatetime, models)
    assert _fields_holding(datetime, models) == []


@pytest.mark.parametrize("annotation", [datetime, datetime | None, dict[str, list[datetime]]])
def test_the_check_sees_a_plain_datetime(annotation):
    """
    GIVEN a model with a plain datetime, bare, optional or nested
    WHEN it is checked
    THEN the field is named
    """
    model = create_model("Probe", moment=(annotation, ...))

    assert _fields_holding(datetime, [model]) == ["Probe.moment"]
