"""City & city x job page quality: no broken strings, no inline style hacks, valid FAQs, guarantee & Pro Credits bridge."""
from __future__ import annotations

import html as htmllib
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app as app_module
from permit_packets import content, locations

client = TestClient(app_module.app)

BROKEN_PATTERNS = (
    "• </p>",
    "Edition on file: .",
    "enforces the  alongside",
    "Last verified: </p>",
    "Last verified against these sources on .",
    "<p></p>",
)


def test_city_and_job_templates_have_no_inline_margin_hacks():
    root = Path(app_module.__file__).parent / "permit_packets" / "templates"
    for name in ("permits_city.html", "permits_job.html"):
        src = (root / name).read_text(encoding="utf-8")
        assert 'style="margin-top' not in src, name


@pytest.mark.parametrize("path", [p for p, _ in locations.location_paths() if p.count("/") in (4, 5)])
def test_no_broken_template_or_jsonld_strings_on_any_city_or_job_page(path):
    raw_html = client.get(path).text
    text = htmllib.unescape(raw_html)
    for bad in BROKEN_PATTERNS:
        assert bad not in text, f"{path} contained broken string: {bad!r}"
    assert content.GUARANTEE in text, path
    assert 'href="/pro-credits/"' in raw_html, path
    desc = re.search(r'<meta name="description" content="([^"]+)"', raw_html)
    assert desc and len(htmllib.unescape(desc.group(1))) <= 155, (path, desc.group(1) if desc else None)
    for raw in re.findall(r'<script type="application/ld\+json">(.*?)</script>', raw_html, re.S):
        block = json.loads(raw)
        if block.get("@type") == "FAQPage":
            for item in block["mainEntity"]:
                answer = item["acceptedAnswer"]["text"]
                assert answer and not answer.startswith(",") and "  " not in answer, (path, answer)
