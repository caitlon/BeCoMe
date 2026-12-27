"""Unit tests for the ASCII check: code and comments fail, strings pass."""

from pathlib import Path

import pytest

from tests.shared.scripts import load_script

ROOT = Path(__file__).resolve().parents[4]
ARROW = "→"
E_ACUTE = "é"
HIT = "non-ASCII in code or comment:"


check = load_script("scripts/ci/check_ascii_comments.py")


def _write(tmp_path: Path, name: str, text: str) -> Path:
    """Write a UTF-8 file under ``tmp_path`` and return its path."""
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _assert_messages(messages: list[str], prefixes: list[str]) -> None:
    """Assert one message per entry: equal to it, or starting with it when it ends open."""
    assert len(messages) == len(prefixes), messages
    for message, prefix in zip(messages, prefixes, strict=True):
        if prefix.endswith((":", HIT)):
            assert message.startswith(prefix), message
        else:
            assert message == prefix, message


class TestPythonSource:
    """What a `.py` file may and may not hold."""

    @pytest.mark.parametrize(
        ("source", "prefixes"),
        [
            pytest.param(f"x = 1\n# a {ARROW} b\n", [f"mod.py:2: {HIT} {ARROW}"], id="comment"),
            pytest.param(f"x = 1  # caf{E_ACUTE}\n", [f"mod.py:1: {HIT} {E_ACUTE}"], id="trailing"),
            pytest.param(
                f"# {ARROW}{ARROW}{E_ACUTE}{ARROW}\n",
                [f"mod.py:1: {HIT} {ARROW}{E_ACUTE}"],
                id="distinct-chars-once",
            ),
            pytest.param(f"caf{E_ACUTE} = 1\n", [f"mod.py:1: {HIT} {E_ACUTE}"], id="identifier"),
            pytest.param(
                f"x = 1\ndef caf{E_ACUTE}():\n    return 1\n", [f"mod.py:2: {HIT}"], id="function"
            ),
            pytest.param(f"x = 1 {ARROW} 2\n", [f"mod.py:1: {HIT} {ARROW}"], id="stray-symbol"),
            pytest.param(
                f'x = 1\ny = f"{{caf{E_ACUTE}}}"\n', [f"mod.py:2: {HIT}"], id="f-string-field"
            ),
            pytest.param("x = (1,\n", ["mod.py: could not tokenize:"], id="untokenizable"),
            pytest.param(
                f"# {ARROW}\nx = (1,\n",
                [f"mod.py:1: {HIT} {ARROW}", "mod.py: could not tokenize:"],
                id="hit-kept-before-tokenize-error",
            ),
        ],
    )
    def test_failures(self, tmp_path, source, prefixes):
        messages = check.check_file(_write(tmp_path, "mod.py", source), "mod.py")

        _assert_messages(messages, prefixes)

    @pytest.mark.parametrize(
        "source",
        [
            f'x = "caf{E_ACUTE} {ARROW}"\n',
            f"x = 'caf{E_ACUTE}'\n",
            f'"""Docstring with {E_ACUTE} and {ARROW}."""\n',
            f'def f():\n    """Return caf{E_ACUTE}."""\n    return 1\n',
            f'x = f"caf{E_ACUTE} {{1 + 1}} {ARROW}"\n',
            f'x = f"{{1}} caf{E_ACUTE}"\n',
            f'x = b"abc" + "{E_ACUTE}"\n',
            f'x = """a\n{E_ACUTE}\nb"""\n',
        ],
    )
    def test_unicode_in_strings_passes(self, tmp_path, source):
        assert check.check_file(_write(tmp_path, "mod.py", source), "mod.py") == []

    def test_unreadable_file_fails(self, tmp_path):
        messages = check.check_file(tmp_path / "missing.py", "missing.py")

        _assert_messages(messages, ["missing.py: could not read:"])

    def test_clean_run_prints_an_ok_summary(self, tmp_path, capsys):
        first = _write(tmp_path, "a.py", "x = 1  # plain\n")
        second = _write(tmp_path, "b.py", f'y = "{E_ACUTE}"\n')

        assert check.main([str(first), str(second)]) == 0
        assert capsys.readouterr().out == "OK: 2 files scanned, code and comments are ASCII\n"

    def test_one_bad_file_fails_the_whole_run(self, tmp_path, capsys):
        good = _write(tmp_path, "good.py", "x = 1\n")
        bad = _write(tmp_path, "bad.py", f"# {ARROW}\n")

        assert check.main([str(good), str(bad)]) == 1
        assert capsys.readouterr().out.splitlines() == [f"{bad}:1: {HIT} {ARROW}"]

    def test_untokenizable_file_fails_the_whole_run(self, tmp_path, capsys):
        good = _write(tmp_path, "good.py", "x = 1\n")
        broken = _write(tmp_path, "broken.py", "x = (1,\n")

        assert check.main([str(good), str(broken)]) == 1
        assert f"{broken}: could not tokenize:" in capsys.readouterr().out


class TestRepository:
    """The tracked tree itself."""

    def test_tracked_files_pass(self, capsys):
        assert check.main([]) == 0, capsys.readouterr().out

    def test_default_scan_includes_a_tracked_python_file(self):
        assert ROOT / "scripts" / "ci" / "check_ascii_comments.py" in check.tracked_files()
