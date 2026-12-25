"""Unit tests for the JSONL reader the evaluation scripts share."""

import traceback

import pytest

from tests.shared.scripts import load_script

eval_rows = load_script("scripts/assistant/eval_rows.py")


class TestReadJsonl:
    """read_jsonl gives each non-blank line's number and value."""

    def test_a_line_separator_inside_a_string_does_not_end_the_line(self, tmp_path):
        """
        GIVEN a file whose one string holds U+2028, U+2029 and U+0085 unescaped
        WHEN it is read
        THEN it is one line, and the string is whole
        """
        # GIVEN
        path = tmp_path / "rows.jsonl"
        path.write_text('{"answer": "a\u2028b\u2029c\u0085d"}\n', encoding="utf-8")

        # WHEN
        lines = eval_rows.read_jsonl(path)

        # THEN
        assert lines == [(1, {"answer": "a\u2028b\u2029c\u0085d"})]

    def test_blank_lines_are_skipped_and_counted(self, tmp_path):
        """
        GIVEN a file with blank lines before, between and after its two values
        WHEN it is read
        THEN only the values come back, each with its line number in the file
        """
        # GIVEN
        path = tmp_path / "rows.jsonl"
        path.write_text("\n[1]\n  \n\n2\n\n", encoding="utf-8")

        # WHEN
        lines = eval_rows.read_jsonl(path)

        # THEN
        assert lines == [(2, [1]), (5, 2)]

    def test_a_line_that_is_not_json_is_named_by_number_and_not_quoted(self, tmp_path):
        """
        GIVEN a file whose third line is cut short and holds a marker
        WHEN it is read
        THEN a ValueError names the file and line 3, and neither its message nor its traceback
             has the line
        """
        # GIVEN
        path = tmp_path / "rows.jsonl"
        path.write_text('{}\n\n{"question": "sentinel\n', encoding="utf-8")

        # WHEN
        with pytest.raises(ValueError, match="is not valid JSON") as raised:
            eval_rows.read_jsonl(path)

        # THEN
        assert str(raised.value) == f"{path}: line 3 is not valid JSON"
        assert "sentinel" not in "".join(traceback.format_exception(raised.value))
