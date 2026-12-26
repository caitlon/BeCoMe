"""What the assistant reads and what can fail under it, as its tests build them.

Each builder gives a valid object. A test names only the fields it is about.
"""

from datetime import UTC, datetime
from typing import Any

import httpx
import openai
from langchain_core.messages import AIMessage
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from api.assistant.rag.retrieval import RetrievedChunk
from api.assistant.views import FuzzyView, OpinionView, ProjectView, ResultView

PROJECT_ID = "3f2b8c1e-5d4a-4e6f-9a7b-1c2d3e4f5a6b"


def make_chunk(
    chunk_text: str = "The compromise is the midpoint.", **overrides: Any
) -> RetrievedChunk:
    """Build a retrieved passage whose indexed text starts with a caption.

    :param chunk_text: The passage's own words.
    :param overrides: Other fields of the passage.
    :return: The passage.
    """
    fields: dict[str, Any] = {
        "text": f"A caption.\n\n{chunk_text}",
        "title": "Method",
        "section": "Step 3",
        "url": None,
        "layer": "public",
        "score": 0.9,
        "chunk_text": chunk_text,
    }
    return RetrievedChunk(**{**fields, **overrides})


def make_project(**overrides: Any) -> ProjectView:
    """Build a project on the 0-100 percent scale.

    :param overrides: Fields to change.
    :return: The project as the assistant sees it.
    """
    fields: dict[str, Any] = {
        "id": PROJECT_ID,
        "name": "Flood Prevention Planning",
        "description": "Example project",
        "scale_min": 0.0,
        "scale_max": 100.0,
        "scale_unit": "%",
        "role": "admin",
    }
    return ProjectView(**{**fields, **overrides})


def make_result(**overrides: Any) -> ResultView:
    """Build the result of the flood case, which has no verdict because its scale has a unit.

    :param overrides: Fields to change.
    :return: The result as the assistant sees it.
    """
    fields: dict[str, Any] = {
        "best_compromise": FuzzyView(lower=11.54, peak=14.19, upper=17.19, centroid=14.31),
        "arithmetic_mean": FuzzyView(lower=17.08, peak=20.38, upper=23.38, centroid=20.28),
        "median": FuzzyView(lower=6.0, peak=8.0, upper=11.0, centroid=8.33),
        "max_error": 5.974358974358974,
        "num_experts": 13,
        "agreement_level": "moderate",
        "likert_value": None,
        "likert_decision": None,
        "calculated_at": datetime(2026, 9, 1, tzinfo=UTC),
    }
    return ResultView(**{**fields, **overrides})


def make_opinion(name: str = "Jana Novakova", position: str = "Hydrologist") -> OpinionView:
    """Build an opinion of 37, 42 and 47, whose centroid is 42.

    :param name: The expert's name.
    :param position: The expert's position.
    :return: The opinion as the assistant sees it.
    """
    return OpinionView(
        expert_name=name,
        position=position,
        lower_bound=37.0,
        peak=42.0,
        upper_bound=47.0,
        centroid=42.0,
    )


def tool_call(name: str, index: int = 1, **args: str) -> AIMessage:
    """Build the message in which a model asks for one tool.

    :param name: The tool.
    :param index: The number in the call's id.
    :param args: The arguments of the tool.
    :return: The message.
    """
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": f"call-{index}", "type": "tool_call"}],
    )


def unavailable_errors() -> list[Exception]:
    """List one error of each kind that means a server or the database is out of reach.

    :return: The errors; most name a host that no reply and no log may show.
    """
    request = httpx.Request("GET", "http://localhost/x")
    return [
        openai.APIConnectionError(request=request),
        openai.APIStatusError(
            "secret-host said no", response=httpx.Response(500, request=request), body=None
        ),
        httpx.ConnectError("secret-host:1234 refused"),
        OperationalError("SELECT 1", {}, Exception("connection to secret-host lost")),
        InterfaceError("SELECT 1", {}, Exception("connection to secret-host closed")),
        PoolTimeoutError("QueuePool limit reached, connection to secret-host timed out"),
    ]
