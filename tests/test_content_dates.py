"""Real content dates: sitemap lastmod, the visible byline and Article dateModified follow the page's content."""
import re

import pytest
from fastapi.testclient import TestClient

import app as app_module
from permit_packets import content_dates, seo

CALC = "/tools/generator-interlock-wire-calculator/"


@pytest.fixture(scope="module")
def client():
    return TestClient(app_module.app)


def _paths():
    return [e.path for e in seo.PAGES.values() if e.indexable and e.sitemap in ("pages", "guides")]


def _guide_path():
    return next(p for p in _paths() if p.startswith("/guides/") and p != "/guides/")


def test_every_indexable_page_has_an_entry():
    data = content_dates.load()
    assert [p for p in _paths() if p not in data] == []


@pytest.mark.parametrize("path", _paths())
def test_fingerprint_matches_stored(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert content_dates.fingerprint(response.text) == content_dates.load()[path]["sha256"], (
        f"Content changed on {path}: run .venv/bin/python tools/update_content_dates.py "
        "and commit permit_packets/content_dates.json")


@pytest.mark.parametrize("path,sitemap", [(CALC, "/sitemap-pages.xml"), (None, "/sitemap-guides.xml")])
def test_sitemap_and_byline_use_the_stored_date(client, path, sitemap):
    path = path or _guide_path()
    stored = content_dates.load()[path]["date"]
    xml = client.get(sitemap).text
    assert re.search(rf"<loc>[^<]*{re.escape(path)}</loc>\s*<lastmod>{stored}</lastmod>", xml)
    assert f"Last reviewed: {content_dates.display_date(stored)}" in client.get(path).text


PAGE = ('<html><body><header>Menu</header><main><h1>Title</h1><p class="byline">By A · Last reviewed: May 1, 2026</p>'
        '<p>Permits cost $100 here.</p><script>var a=1;</script></main><footer>Foot</footer></body></html>')


def test_fingerprint_ignores_prices_byline_and_chrome():
    base = content_dates.fingerprint(PAGE)
    assert content_dates.fingerprint(PAGE.replace("$100", "$1,250.50")) == base
    assert content_dates.fingerprint(PAGE.replace("May 1, 2026", "June 9, 2027")) == base
    assert content_dates.fingerprint(PAGE.replace("Menu", "Other nav").replace("Foot", "New footer")) == base


def test_fingerprint_changes_with_a_word_in_main():
    assert content_dates.fingerprint(PAGE.replace("Permits cost", "Permits price")) != content_dates.fingerprint(PAGE)
