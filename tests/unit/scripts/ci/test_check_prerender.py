"""Unit tests for `scripts/ci/check-prerender.sh`: app routes, FAQ answers and the preview text.

The real script runs inside a throwaway project with a tiny build, and with a stub `docker` and a
stub `curl` first on PATH, so no test builds an image or sends a request. Every answer of the
stub `curl` is the app shell, so the script prints a PASS line for each app route it fetches.
The other checks fail against the tiny build, which these tests ignore.
"""

import html
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "ci" / "check-prerender.sh"
READERS = Path("tests", "shared", "reader_languages.json")
REPOSITORY_CONF = (ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")
REPOSITORY_LINE = next(
    line
    for line in REPOSITORY_CONF.splitlines(keepends=True)
    if line.lstrip().startswith("location ~ ^/(")
)
# A fixed allowlist inside the repository's config, so that a route added there changes no test.
ALLOWLIST_LINE = (
    r"    location ~ ^/(login|register|forgot-password|reset-password|verify-email"
    r"|projects|projects/[^/\s]+|profile|onboarding)/?\z {"
    "\n"
)
NGINX_CONF = REPOSITORY_CONF.replace(REPOSITORY_LINE, ALLOWLIST_LINE)
SAMPLE_ROUTES = [
    "/login",
    "/register",
    "/forgot-password",
    "/reset-password",
    "/verify-email",
    "/projects",
    "/projects/123",
    "/profile",
    "/profile/",
    "/onboarding",
]
# Answers with each character that React escapes in a text.
ANSWERS = {
    "en": ["Press 'Update' & wait.", 'A "best" value, <= 5 -> done.'],
    "cs": ["Klikněte na 'Uložit' & počkejte.", 'Hodnota "nejlepší", <= 5 -> hotovo.'],
}
APP_SHELL_PASS = re.compile(r"^  PASS  GET (\S+): 200, the app shell with noindex$", re.MULTILINE)

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="the script reads the build and nginx.conf with `node`"
)

ENTRY_SERVER = """export const publicRoutes = ['/', '/about', '/case-study/sample'];
export const pageMeta = async (route, language) => ({
  title: `Title ${route} ${language}`, description: `About ${route}`, skipLink: 'Skip',
  imageAlt: language === 'en' ? 'Picture' : 'Obrazek',
});
export const notFoundMeta = async () => ({ title: 'Not found' });
"""
DOCKER_STUB = """#!/bin/sh
echo "$*" >> "$STUB_DOCKER_LOG"
case "$1" in
  port) echo 127.0.0.1:1 ;;
  *) echo stub ;;
esac
"""
CURL_STUB = """#!/bin/sh
body=
headers=
status=
while [ $# -gt 1 ]; do
  case "$1" in
    -o) body=$2; shift ;;
    -D) headers=$2; shift ;;
    -w) status=200; shift ;;
  esac
  shift
done
echo "$1" >> "$STUB_CURL_LOG"
if [ -n "$body" ]; then
  printf '%s\\n' '<div id="root"></div>' '<meta name="robots" content="noindex" />' > "$body"
fi
if [ -n "$headers" ]; then
  printf '%s\\r\\n' 'content-security-policy: default-src' 'cache-control: no-cache' > "$headers"
fi
printf '%s' "$status"
"""


class Check(NamedTuple):
    """Outcome of one run of the script."""

    process: subprocess.CompletedProcess[str]
    app_routes: list[str]
    docker_calls: list[str]
    curl_calls: list[str]


def _replaced(old: str, new: str) -> str:
    """Return the sample nginx.conf with `old` replaced, failing when nothing changed."""
    changed = NGINX_CONF.replace(old, new)
    assert changed != NGINX_CONF, f"replacing {old!r} left nginx.conf as it was"
    return changed


def _lines(log: Path) -> list[str]:
    """Return the lines a stub wrote, none when it never ran."""
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def _faq(answers: list[str]) -> str:
    """Return a locale file of the FAQ that holds `answers` in one category."""
    entries = {f"q{number}": {"question": "?", "answer": a} for number, a in enumerate(answers)}
    return json.dumps({"title": "FAQ", "results": {"intro": "About", **entries}})


def _faq_page(answers: list[str], head: str = "", box: str = 'hidden="until-found"') -> str:
    """Return a built FAQ page as React writes it, with `answers` inside the root."""
    divs = "".join(
        f'<div class="a" {box}><div class="b">{html.escape(answer)}</div></div>'
        for answer in answers
    )
    return f'<head>{head}</head><body><div id="root" data-route="/faq">{divs}</div></body>\n'


def _about_page(image_alt: str) -> str:
    """Return the built Czech page of /about with the texts of the stub renderer."""
    return (
        '<html lang="cs" data-page-language="cs"><head><title>Title /about cs</title>\n'
        '<meta name="description" content="About /about" />\n'
        f'<meta property="og:image:alt" content="{image_alt}" />\n'
        '<link rel="canonical" href="https://www.becomify.app/about" /></head>\n'
        '<body><a class="skip-to-content">Skip</a>'
        '<div id="root" data-route="/about"><h1>About</h1></div></body></html>\n'
    )


def _check(
    tmp_path: Path,
    nginx_conf: str,
    *args: str,
    faq_files: dict[str, str] | None = None,
    other_files: dict[str, str] | None = None,
) -> Check:
    """Run a copy of the script in a throwaway project that holds `nginx_conf`.

    :param faq_files: contents that replace the FAQ's locale files and pages, by path in frontend/
    :param other_files: contents of files beside the FAQ's, by path in frontend/
    """
    project = tmp_path / "project"
    frontend = project / "frontend"
    for folder in (project / "scripts" / "ci", frontend / "dist", frontend / "dist-ssr"):
        folder.mkdir(parents=True)
    script = Path(shutil.copy(SCRIPT, project / "scripts" / "ci"))
    (project / READERS).parent.mkdir(parents=True)
    shutil.copy(ROOT / READERS, project / READERS)
    (frontend / "nginx.conf").write_text(nginx_conf, encoding="utf-8")
    (frontend / "package.json").write_text('{"type": "module"}\n', encoding="utf-8")
    (frontend / "dist" / "index.html").write_text('<div id="root"></div>\n', encoding="utf-8")
    (frontend / "dist-ssr" / "entry-server.js").write_text(ENTRY_SERVER, encoding="utf-8")
    files = {}
    for language, page in (("en", "index.html"), ("cs", "index.cs.html")):
        files[f"src/i18n/locales/{language}/faq.json"] = _faq(ANSWERS[language])
        files[f"dist/faq/{page}"] = _faq_page(ANSWERS[language])
    for name, content in (files | (faq_files or {}) | (other_files or {})).items():
        (frontend / name).parent.mkdir(parents=True, exist_ok=True)
        (frontend / name).write_text(content, encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    env = dict(os.environ)
    env["PATH"] = str(bin_dir) + os.pathsep + os.environ["PATH"]
    env["STUB_DOCKER_LOG"] = str(tmp_path / "docker.log")
    env["STUB_CURL_LOG"] = str(tmp_path / "curl.log")
    for name, body in (("docker", DOCKER_STUB), ("curl", CURL_STUB)):
        stub = bin_dir / name
        stub.write_text(body, encoding="utf-8")
        stub.chmod(0o755)
        assert shutil.which(name, path=env["PATH"]) == str(stub), f"{name} is not the stub"

    process = subprocess.run(  # noqa: S603 - fixed argv, no shell; docker and curl are stubs
        [str(script), *args], env=env, capture_output=True, text=True, timeout=60, check=False
    )
    return Check(
        process,
        APP_SHELL_PASS.findall(process.stdout),
        _lines(tmp_path / "docker.log"),
        _lines(tmp_path / "curl.log"),
    )


def test_every_route_of_the_allowlist_is_fetched_once(tmp_path: Path) -> None:
    """GIVEN a known allowlist, WHEN checking the image, THEN each app route is fetched once."""
    result = _check(tmp_path, NGINX_CONF, "--docker")

    assert sorted(result.app_routes) == sorted(SAMPLE_ROUTES), result.process.stderr


def test_repository_allowlist_is_read_whole(tmp_path: Path) -> None:
    """GIVEN the repository's nginx.conf, WHEN checking the image, THEN every entry is fetched."""
    result = _check(tmp_path, REPOSITORY_CONF, "--docker")

    entries = REPOSITORY_LINE.count("|") + 1
    assert len(set(result.app_routes) - {"/profile/"}) == entries, result.process.stderr


def test_route_added_to_the_allowlist_alone_is_fetched(tmp_path: Path) -> None:
    """GIVEN two routes added to nginx.conf only, WHEN checking the image, THEN both are fetched."""
    conf = _replaced("|onboarding)", r"|onboarding|billing|teams/[^/\s]+/members/[^/\s]+)")

    result = _check(tmp_path, conf, "--docker")

    expected = [*SAMPLE_ROUTES, "/billing", "/teams/123/members/123"]
    assert sorted(result.app_routes) == sorted(expected), result.process.stderr


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        pytest.param(ALLOWLIST_LINE, "", "has no allowlist location line", id="missing"),
        pytest.param(
            ALLOWLIST_LINE,
            "    # " + ALLOWLIST_LINE.lstrip(),
            "has no allowlist location line",
            id="commented-out",
        ),
        pytest.param(
            ALLOWLIST_LINE, ALLOWLIST_LINE * 2, "has 2 allowlist location lines", id="twice"
        ),
        pytest.param(
            ALLOWLIST_LINE,
            "    location ~ ^/()/?\\z {\n",
            "the allowlist in frontend/nginx.conf is empty",
            id="empty-list",
        ),
        pytest.param("(login|", "(login||", 'does not know: ""', id="empty-entry"),
        pytest.param(
            "|onboarding)",
            r"|onboarding|users/\d+)",
            r'does not know: "users/\d+"',
            id="escape",
        ),
        pytest.param(
            "|onboarding)", "|onboarding|(a|b))", 'does not know: "(a"', id="nested-group"
        ),
        pytest.param("|onboarding)", "|onboarding|log.n)", 'does not know: "log.n"', id="dot"),
    ],
)
def test_allowlist_the_script_cannot_read_stops_before_any_fetch(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    """GIVEN a broken allowlist, WHEN checking the image, THEN it exits 2 before docker and curl."""
    result = _check(tmp_path, _replaced(old, new), "--docker")

    stderr = result.process.stderr
    assert result.process.returncode == 2, stderr
    assert stderr.startswith("error: ")
    assert "frontend/nginx.conf" in stderr
    assert message in stderr
    assert len(stderr.splitlines()) == 1, stderr
    assert result.docker_calls == []
    assert result.curl_calls == []


def test_broken_allowlist_fails_the_local_run_too(tmp_path: Path) -> None:
    """GIVEN no allowlist line, WHEN checking the build without --docker, THEN it exits 2."""
    result = _check(tmp_path, _replaced(ALLOWLIST_LINE, ""))

    assert result.process.returncode == 2, result.process.stderr
    assert "has no allowlist location line" in result.process.stderr
    assert result.docker_calls == []


def test_answers_of_the_faq_in_its_pages_pass(tmp_path: Path) -> None:
    """GIVEN escaped answers in both FAQ pages, WHEN checking, THEN both languages pass."""
    result = _check(tmp_path, NGINX_CONF)

    for language in ("en", "cs"):
        passed = f"  PASS  /faq ({language}): every answer is in the page"
        assert passed in result.process.stdout.splitlines(), result.process.stderr


def test_answer_missing_from_the_root_fails_with_its_key(tmp_path: Path) -> None:
    """GIVEN a Czech answer only in the page's head, WHEN checking, THEN its key fails."""
    kept, dropped = ANSWERS["cs"]
    page = _faq_page([kept], head=f"<title>{html.escape(dropped)}</title>")

    result = _check(tmp_path, NGINX_CONF, faq_files={"dist/faq/index.cs.html": page})

    failed = [line for line in result.process.stderr.splitlines() if "/faq" in line]
    assert failed == ["  FAIL  /faq (cs): the answer of results.q1 is not in the page"]
    assert result.process.returncode == 1


@pytest.mark.parametrize("box", ["", 'hidden=""', 'data-until-found=""'])
def test_answer_outside_a_searchable_box_fails_with_its_key(tmp_path: Path, box: str) -> None:
    """GIVEN English answers whose boxes lack the attribute, WHEN checking, THEN each key fails."""
    page = _faq_page(ANSWERS["en"], box=box)

    result = _check(tmp_path, NGINX_CONF, faq_files={"dist/faq/index.html": page})

    failed = [line for line in result.process.stderr.splitlines() if "/faq" in line]
    assert failed == [
        f'  FAIL  /faq (en): the answer of results.q{number} is not in a box with hidden="until-found"'
        for number in (0, 1)
    ]


def test_locale_file_without_answers_stops_the_run(tmp_path: Path) -> None:
    """GIVEN a locale file with no answer, WHEN checking, THEN it exits 2 and names the file."""
    empty = {"src/i18n/locales/en/faq.json": _faq([])}

    result = _check(tmp_path, NGINX_CONF, faq_files=empty)

    assert result.process.returncode == 2, result.process.stderr
    assert "locales/en/faq.json holds no answer" in result.process.stderr


@pytest.mark.parametrize(
    ("czech_text", "page_text", "line"),
    [
        pytest.param("Obrazek", "Obrazek", "  PASS  /about (cs)", id="czech"),
        pytest.param("Obrazek", "Picture", "  FAIL  /about (cs): image-alt", id="english"),
        pytest.param("Picture", "Picture", "  FAIL  /about (cs): image-alt", id="english-twice"),
    ],
)
def test_preview_picture_of_a_czech_page_is_described_in_czech(
    tmp_path: Path, czech_text: str, page_text: str, line: str
) -> None:
    """GIVEN a Czech page, WHEN checking, THEN the preview text passes only when it is Czech."""
    files = {
        "dist-ssr/entry-server.js": ENTRY_SERVER.replace("'Obrazek'", f"'{czech_text}'"),
        "dist/about/index.cs.html": _about_page(page_text),
    }

    result = _check(tmp_path, NGINX_CONF, other_files=files)

    output = result.process.stdout.splitlines() + result.process.stderr.splitlines()
    assert [printed for printed in output if "/about (cs)" in printed] == [line]


@pytest.mark.parametrize(
    ("page_text", "line"),
    [
        pytest.param(
            "Picture",
            "  PASS  404.html: not-found title, noindex, no canonical, no data-route",
            id="english",
        ),
        pytest.param("Obrazek", "  FAIL  404.html: image-alt", id="other"),
    ],
)
def test_preview_picture_of_the_404_page_is_described_in_english(
    tmp_path: Path, page_text: str, line: str
) -> None:
    """GIVEN a 404 page, WHEN checking, THEN its preview text passes only when it is English."""
    page = (
        "<head><title>Not found</title>\n"
        f'<meta property="og:image:alt" content="{page_text}" />\n'
        '<meta name="robots" content="noindex" /></head>\n'
        '<body><div id="root"><h1>404</h1></div></body>\n'
    )

    result = _check(tmp_path, NGINX_CONF, other_files={"dist/404.html": page})

    output = result.process.stdout.splitlines() + result.process.stderr.splitlines()
    assert [
        printed for printed in output if "404.html:" in printed and "inline" not in printed
    ] == [line]
