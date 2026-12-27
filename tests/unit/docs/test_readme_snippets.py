"""The Python snippets of src/README.md run as written and print what the page says."""

import contextlib
import io
import re
from pathlib import Path

import pytest

from tests.reference.budget_case import BUDGET_CASE
from tests.reference.floods_case import FLOODS_CASE
from tests.reference.pendlers_case import PENDLERS_CASE

ROOT = Path(__file__).resolve().parents[3]
README = ROOT / "src" / "README.md"
# A python block and, when a text block stands right under it, the whole output it shows.
SNIPPET = re.compile(
    r"^```python\n(.*?)^```\n(?:\n?```text\n(.*?)^```$)?", re.MULTILINE | re.DOTALL
)
# Marks the line of a snippet that is there to show what does not work.
FAILS_ON_PURPOSE = "# Will fail"


def test_the_snippets_run_and_print_what_they_state(monkeypatch: pytest.MonkeyPatch):
    """
    GIVEN the Python snippets of src/README.md, in the order of the page
    WHEN they run one after another in one namespace, from the repository root
    THEN each print with a comment gives the value the comment states
    AND each snippet with a text block under it prints that block, with the reference numbers
    """
    # GIVEN
    monkeypatch.chdir(ROOT)
    snippets = SNIPPET.findall(README.read_text(encoding="utf-8"))

    # WHEN
    namespace: dict[str, object] = {}
    values: list[tuple[str, str]] = []
    outputs: list[tuple[str, str]] = []
    for snippet, shown in snippets:
        code = "\n".join(line for line in snippet.splitlines() if FAILS_ON_PURPOSE not in line)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exec(compile(code, str(README), "exec"), namespace)  # noqa: S102 - our own page
        if shown:
            outputs.append((shown, output.getvalue()))
            continue
        comments = re.findall(r"^\s*print\(.*?\)(?:  # (.*))?$", code, re.MULTILINE)
        printed = output.getvalue().splitlines()
        values += [(c.strip('"'), p) for c, p in zip(comments, printed, strict=True) if c]

    # THEN
    assert len(values) >= 5, "the stated values were not found"
    assert [stated for stated, _ in values] == [printed for _, printed in values]
    assert outputs, "no snippet with its output in a text block was found"
    for shown, printed_output in outputs:
        assert printed_output == shown
    reference = [
        f"{case['expected_result'][key]:.4f}"
        for case in (BUDGET_CASE, FLOODS_CASE, PENDLERS_CASE)
        for key in ("best_compromise_centroid", "mean_centroid", "median_of_centroids", "max_error")
    ]
    assert re.findall(r"\d+\.\d{4}", "".join(shown for shown, _ in outputs)) == reference
