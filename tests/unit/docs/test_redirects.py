"""The redirects of the documentation site lead from addresses without a page to pages.

Cloudflare Pages reads `docs/_redirects` from the built folder. It follows a rule even where a
page stands at its address, ignores a line it cannot read, and matches an address with and
without the slash at its end by two rules.
"""

from collections import defaultdict
from pathlib import Path

import pytest

pytest.importorskip("mkdocs", reason="the docs extra builds the site")

from mkdocs.commands.build import build
from mkdocs.config import load_config

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build the site of the repository into a temporary folder."""
    folder = tmp_path_factory.mktemp("site")
    build(load_config(str(ROOT / "mkdocs.yml"), site_dir=str(folder)))
    return folder


def _has_page(site: Path, address: str) -> bool:
    """Tell whether the built site has a page at an address such as `/development/`."""
    return (site / address.strip("/") / "index.html").is_file()


def test_every_redirect_leads_from_a_free_address_to_a_page(site: Path):
    """
    GIVEN the built site with its `_redirects` file
    WHEN each rule is read against the built pages
    THEN it is a permanent redirect from an address without a page to an address with one
    AND the address is redirected both with and without the slash at its end
    """
    # GIVEN
    lines = (site / "_redirects").read_text(encoding="utf-8").splitlines()
    rules = [line.split() for line in lines if line.strip() and not line.startswith("#")]

    # WHEN
    targets: dict[str, dict[str, str]] = defaultdict(dict)
    for source, target, code in rules:
        assert source.startswith("/"), f"{source} does not start at the root of the site"
        assert target.startswith("/"), f"{target} does not start at the root of the site"
        assert not target.startswith("//"), f"{target} names another host"
        assert code == "301", f"{source} is not a permanent redirect"
        assert not _has_page(site, source), f"{source} has a page, which the rule would hide"
        assert target.endswith("/"), f"{target} costs a second redirect to its slash"
        assert _has_page(site, target), f"{source} leads to {target}, which has no page"
        spellings = targets[source.rstrip("/")]
        assert source not in spellings, f"{source} has two rules, and only the first one counts"
        spellings[source] = target

    # THEN
    assert "/uml-diagrams" in targets, "the page of the diagrams has lost its redirect"
    for address, found in targets.items():
        assert set(found) == {address, f"{address}/"}, f"{address} lacks one of its two rules"
        assert len(set(found.values())) == 1, f"the two rules of {address} lead apart"
