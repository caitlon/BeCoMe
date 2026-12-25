"""The Python snippets of src/README.md run as written and print what their comments say."""

import contextlib
import io
import re
from pathlib import Path

README = Path(__file__).resolve().parents[3] / "src" / "README.md"
# Marks the line of a snippet that is there to show what does not work.
FAILS_ON_PURPOSE = "# Will fail"


def test_the_snippets_run_and_print_what_they_state():
    """
    GIVEN the Python snippets of src/README.md, in the order of the page
    WHEN they run one after another in one namespace
    THEN each print with a comment gives the value the comment states
    """
    # GIVEN
    text = README.read_text(encoding="utf-8")
    snippets = re.findall(r"^```python\n(.*?)^```$", text, re.MULTILINE | re.DOTALL)

    # WHEN
    namespace: dict[str, object] = {}
    values: list[tuple[str, str]] = []
    for snippet in snippets:
        code = "\n".join(line for line in snippet.splitlines() if FAILS_ON_PURPOSE not in line)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exec(compile(code, str(README), "exec"), namespace)  # noqa: S102 - our own page
        comments = re.findall(r"^\s*print\(.*?\)(?:  # (.*))?$", code, re.MULTILINE)
        printed = output.getvalue().splitlines()
        values += [(c.strip('"'), p) for c, p in zip(comments, printed, strict=True) if c]

    # THEN
    assert len(values) >= 5, "the stated values were not found"
    assert [stated for stated, _ in values] == [printed for _, printed in values]
