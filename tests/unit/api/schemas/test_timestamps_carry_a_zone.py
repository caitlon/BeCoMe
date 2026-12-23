"""A schema may hold a timestamp only as pydantic's ``AwareDatetime``.

Every other timestamp type takes a value without an offset and sends it as it is, which breaks
the ``date-time`` format the OpenAPI document declares.
"""

import importlib
import pkgutil
from collections.abc import Iterator
from datetime import datetime
from typing import Any, get_args

import pytest
from pydantic import (
    AwareDatetime,
    BaseModel,
    FutureDatetime,
    NaiveDatetime,
    PastDatetime,
    computed_field,
    create_model,
)

import api.schemas

_ZONELESS = (datetime, NaiveDatetime, PastDatetime, FutureDatetime)


def _types(annotation: Any) -> Iterator[Any]:
    """Yield an annotation and every type inside it, at any depth."""
    yield annotation
    for argument in get_args(annotation):
        yield from _types(argument)


def _fields_holding(kinds: tuple[Any, ...], models: list[type[BaseModel]]) -> list[str]:
    """Name the fields of the models, computed ones included, whose type contains one of the kinds."""
    return [
        f"{model.__name__}.{name}"
        for model in models
        for name, annotation in [
            *((name, field.annotation) for name, field in model.model_fields.items()),
            *((name, field.return_type) for name, field in model.model_computed_fields.items()),
        ]
        if any(found in kinds for found in _types(annotation))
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


def test_every_timestamp_of_a_schema_is_an_aware_datetime():
    """
    GIVEN every model under api/schemas
    WHEN the types of its fields are read
    THEN timestamps are AwareDatetime and none has a type that takes a value without a zone
    """
    models = _schema_models()

    assert _fields_holding((AwareDatetime,), models)
    assert _fields_holding(_ZONELESS, models) == []


@pytest.mark.parametrize(
    "annotation", [*_ZONELESS, datetime | None, NaiveDatetime | None, dict[str, list[datetime]]]
)
def test_the_check_sees_a_timestamp_without_a_zone(annotation):
    """
    GIVEN a model with a zoneless timestamp type, bare, optional or nested
    WHEN it is checked
    THEN the field is named
    """
    model = create_model("Probe", moment=(annotation, ...))

    assert _fields_holding(_ZONELESS, [model]) == ["Probe.moment"]


def test_the_check_sees_a_computed_field():
    """
    GIVEN a model that computes a plain datetime
    WHEN it is checked
    THEN the field is named
    """

    class Probe(BaseModel):
        @computed_field
        @property
        def moment(self) -> datetime:
            return datetime(2026, 1, 2)

    assert _fields_holding(_ZONELESS, [Probe]) == ["Probe.moment"]
