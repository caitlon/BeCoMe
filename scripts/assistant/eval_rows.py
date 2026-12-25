"""The evaluation scripts' reader of JSONL files and of the runner's rows.

Standard library only: the grader imports it and needs no setting of the application.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class RunRefusedError(Exception):
    """The run must not start; the message says why."""


class JsonLineError(ValueError):
    """A line of a JSONL file is not valid JSON.

    :param number: The line's number in the file, from 1.
    """

    def __init__(self, number: int) -> None:
        super().__init__(f"line {number} is not valid JSON")
        self.number = number


def read_jsonl(path: Path) -> list[tuple[int, Any]]:
    """Decode every non-blank line of a JSONL file.

    :param path: The file.
    :return: ``(line number from 1, decoded value)`` per non-blank line, in file order.
    :raises JsonLineError: If a line is not valid JSON. The message has the number of the
        line only, so no text of the file reaches it.
    :raises OSError: If the file cannot be read.
    """
    lines = []
    # Split on "\n" alone: str.splitlines also breaks at U+2028, U+2029 and U+0085, which a
    # text may hold unescaped.
    for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), start=1):
        if not line.strip():
            continue
        try:
            lines.append((number, json.loads(line)))
        except json.JSONDecodeError:
            raise JsonLineError(number) from None
    return lines


def _row_problem(row: Any) -> str | None:
    """Say why a decoded output line is not an eval row, or None when it is.

    :param row: One decoded JSON line.
    :return: The failed condition, such as ``no status``, or None.
    """
    if not isinstance(row, dict):
        return "not a JSON object"
    for field in ("id", "arm", "status"):
        if field not in row:
            return f"no {field}"
        if not isinstance(row[field], str):
            return f"{field} is not a string"
    return None


def read_rows(path: Path) -> list[dict[str, Any]]:
    """Read every row of an output file, oldest first.

    :param path: The output JSONL; it may not exist yet.
    :return: The rows, or an empty list.
    :raises RunRefusedError: If a line is not valid JSON, for instance a last line cut short
        by a crash, or is JSON but not an object whose ``id``, ``arm`` and ``status`` are
        strings; the message names the line and the failed condition.
    """
    if not path.exists():
        return []
    try:
        lines = read_jsonl(path)
    except JsonLineError as exc:
        raise RunRefusedError(f"{path}: {exc}") from None
    rows = []
    for number, row in lines:
        reason = _row_problem(row)
        if reason is not None:
            raise RunRefusedError(f"{path}: line {number} is not an eval row: {reason}")
        rows.append(row)
    return rows


def latest_rows(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """Return the winning row per ``(id, arm)``: the last one written.

    A failed turn that was asked again with ``--retry-failed`` has two rows; the later wins.

    :param path: The output JSONL; it may not exist yet.
    :return: ``{(id, arm): row}``.
    :raises RunRefusedError: If a line is not an eval row; see :func:`read_rows`.
    """
    return {(row["id"], row["arm"]): row for row in read_rows(path)}
