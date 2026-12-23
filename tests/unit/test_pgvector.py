"""Tests for the answer whether a PostgreSQL has pgvector, on fake installations."""

from pathlib import Path

import pytest

from tests.shared.pgvector import pgvector_is_missing


def _install(root: Path, pg_config: str | None, extensions: tuple[str, ...] | None) -> str:
    """Lay out a PostgreSQL under ``root`` and return the path of its ``pg_ctl``.

    :param root: the folder of the installation
    :param pg_config: the body of the ``pg_config`` script, or None for an install without one
    :param extensions: the control files it has, or None for an install without their folder
    """
    programs = root / "bin"
    programs.mkdir(parents=True)
    (programs / "pg_ctl").touch()
    if pg_config is not None:
        script = programs / "pg_config"
        script.write_text(f"#!/bin/sh\n{pg_config}\n")
        script.chmod(0o755)
    if extensions is not None:
        folder = root / "share" / "extension"
        folder.mkdir(parents=True)
        for name in extensions:
            (folder / name).touch()
    return str(programs / "pg_ctl")


def _names_share(root: Path) -> str:
    """Return a ``pg_config`` body that names the share folder of ``root`` and nothing else."""
    return f'[ "$1" = --sharedir ] && echo "{root}/share"'


class TestPgvectorIsMissing:
    """Only an installation that was read and holds no pgvector counts as one without it."""

    def test_an_extension_folder_without_pgvector_is_missing_it(self, tmp_path):
        """
        GIVEN a PostgreSQL whose extension folder holds another extension only
        WHEN it is asked for pgvector
        THEN pgvector is missing
        """
        pg_ctl = _install(tmp_path, _names_share(tmp_path), ("plpgsql.control",))

        assert pgvector_is_missing(pg_ctl)

    def test_an_extension_folder_with_pgvector_is_not_missing_it(self, tmp_path):
        """
        GIVEN a PostgreSQL whose extension folder holds the control file of pgvector
        WHEN it is asked for pgvector
        THEN pgvector is not missing
        """
        pg_ctl = _install(tmp_path, _names_share(tmp_path), ("plpgsql.control", "vector.control"))

        assert not pgvector_is_missing(pg_ctl)

    def test_a_link_to_the_programs_is_followed_to_the_installation(self, tmp_path):
        """
        GIVEN a link to pg_ctl in a folder that has a pg_config of another PostgreSQL
        WHEN the link is asked for pgvector
        THEN the answer is the one of the PostgreSQL the link leads to
        """
        linked = tmp_path / "linked"
        pg_ctl = _install(linked, _names_share(linked), ("plpgsql.control",))
        other = tmp_path / "other"
        link = Path(_install(other, _names_share(other), ("vector.control",)))
        link.unlink()
        link.symlink_to(pg_ctl)

        assert pgvector_is_missing(str(link))

    @pytest.mark.parametrize(
        ("pg_config", "extensions"),
        [
            pytest.param(None, ("plpgsql.control",), id="no-pg_config"),
            pytest.param(
                'echo "$(dirname "$0")/../share"; exit 1',
                ("plpgsql.control",),
                id="pg_config-fails-after-an-answer",
            ),
            pytest.param("true", ("plpgsql.control",), id="pg_config-says-nothing"),
            pytest.param("echo /nowhere", ("plpgsql.control",), id="folder-does-not-exist"),
        ],
    )
    def test_an_installation_that_cannot_be_read_is_not_missing_it(
        self, tmp_path, monkeypatch, pg_config, extensions
    ):
        """
        GIVEN a PostgreSQL that does not say where its extensions are, and a current folder that
            looks like the shared folder of one without pgvector
        WHEN it is asked for pgvector
        THEN pgvector does not count as missing, so the tests that need it run
        """
        pg_ctl = _install(tmp_path, pg_config, extensions)
        monkeypatch.chdir(tmp_path / "share")

        assert not pgvector_is_missing(pg_ctl)

    def test_no_postgresql_is_not_missing_pgvector(self):
        """
        GIVEN a machine without PostgreSQL
        WHEN it is asked for pgvector
        THEN the answer is no, because the skip for PostgreSQL itself gives the reason
        """
        assert not pgvector_is_missing(None)
