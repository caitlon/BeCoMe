"""Every deployed service runs one uvicorn worker, which the exception hook relies on."""

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_WHY = (
    "with a second worker, multiprocessing prints the exception that ends one with its message; "
    "read the paragraph on UVICORN_WORKERS in docs/security.md first"
)


def _read(path: str) -> str:
    return (_ROOT / path).read_text(encoding="utf-8")


def test_no_deploy_file_starts_a_second_worker():
    """
    GIVEN the image, the compose file and the Railway configuration
    WHEN the number of workers each one sets is read
    THEN the two defaults are 1 and Railway sets none, so the image's default holds there
    """
    image = re.findall(r"^\s*ENV\s+UVICORN_WORKERS[= ]\s*(\S+)", _read("docker/Dockerfile"), re.M)
    compose = re.findall(
        r"^\s*(?:-\s*)?UVICORN_WORKERS\s*[:=]\s*(.+?)\s*$",
        _read("docker/docker-compose.yml"),
        re.M,
    )
    railway = [
        line
        for line in _read(".railway/railway.ts").splitlines()
        if "UVICORN_WORKERS" in line and not line.lstrip().startswith("//")
    ]

    flags = re.findall(r"--workers[= ](\S+)", _read("docker/Dockerfile"))

    assert image == ["1"], _WHY
    assert flags == ["${UVICORN_WORKERS}"], _WHY
    assert compose == ["${UVICORN_WORKERS:-1}"], _WHY
    assert railway == [], _WHY


def test_the_paragraph_the_message_names_exists():
    """
    GIVEN the message above
    WHEN docs/security.md is read
    THEN it has a paragraph that names the variable
    """
    assert "`UVICORN_WORKERS`" in _read("docs/security.md")
